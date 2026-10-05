"""Record, validate, and persist Asset Handover events with atomic PDF evidence."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PyQt6.QtGui import QImage

from mono365.asset_handover.filenames import allocate_pdf_path
from mono365.asset_handover.hashing import sha256_file
from mono365.asset_handover.models import (
    ACCESSORY,
    AlreadyReturnedError,
    DEVICE,
    DOCUMENT_GENERATED,
    DocumentGenerationError,
    EmployeeSnapshot,
    HandoverDraft,
    HandoverEvent,
    HandoverItem,
    HandoverItemDraft,
    HandoverValidationError,
    MANUAL,
    RETURN,
    SUPPLY,
)
from mono365.asset_handover.pdf import write_handover_pdf
from mono365.asset_handover.store import AssetHandoverStore, utc_now_iso

PdfWriter = Callable[..., None]

logger = logging.getLogger(__name__)


def item_from_intune_device(device, *, quantity: int = 1) -> HandoverItemDraft:
    os_name = " ".join(
        part
        for part in (
            getattr(device, "operating_system", None),
            getattr(device, "os_version", None),
        )
        if part
    ) or None
    metadata = {
        "intune_device_id": device.id,
        "entra_device_id": device.azure_ad_device_id,
        "serial": device.serial_number,
        "device_name": device.device_name,
        "manufacturer": device.manufacturer,
        "model": device.model,
        "os": os_name,
        "ownership": device.owner_type,
        "assigned_upn": device.user_principal_name,
        "captured_at": utc_now_iso(),
    }
    return HandoverItemDraft(
        item_kind=DEVICE,
        display_name=device.device_name or device.serial_number or "Managed device",
        quantity=quantity,
        asset_identifier=device.id,
        serial=device.serial_number,
        manufacturer=device.manufacturer,
        model=device.model,
        os_name=os_name,
        ownership=device.owner_type,
        assigned_upn=device.user_principal_name,
        entra_device_id=device.azure_ad_device_id,
        intune_device_id=device.id,
        metadata=metadata,
    )


def item_manual(
    *,
    asset_type: str,
    serial: str | None,
    description: str | None,
    quantity: int = 1,
) -> HandoverItemDraft:
    label = description or asset_type
    return HandoverItemDraft(
        item_kind=MANUAL,
        display_name=label,
        quantity=quantity,
        asset_identifier=asset_type,
        serial=serial,
        metadata={"asset_type": asset_type, "manual": True},
    )


def item_accessory(
    name: str,
    *,
    quantity: int = 1,
    custom_text: str | None = None,
) -> HandoverItemDraft:
    display = custom_text.strip() if custom_text else name
    return HandoverItemDraft(
        item_kind=ACCESSORY,
        display_name=display,
        quantity=quantity,
        asset_identifier=name,
        metadata={"accessory": name},
    )


def employee_from_live_user(user) -> EmployeeSnapshot:
    return EmployeeSnapshot(
        display_name=user.display_name or user.user_principal_name or "Unknown user",
        upn=user.user_principal_name,
        object_id=user.id,
        department=getattr(user, "department", None),
        company=getattr(user, "company_name", None),
        job_title=getattr(user, "job_title", None),
        resolved_from_graph=True,
    )


def review_text(draft: HandoverDraft) -> str:
    heading = "ASSET SUPPLY" if draft.event_type == SUPPLY else "ASSET RETURN"
    employee = draft.employee
    lines = [
        heading,
        "",
        "Employee",
        employee.display_name,
        employee.upn or "",
        "",
    ]
    devices = [item for item in draft.items if item.item_kind in {DEVICE, MANUAL}]
    accessories = [item for item in draft.items if item.item_kind == ACCESSORY]
    if devices:
        lines.append("Devices")
        for item in devices:
            lines.append(item.display_name)
            if item.serial:
                lines.append(f"Serial: {item.serial}")
        lines.append("")
    if accessories:
        lines.append("Accessories")
        for item in accessories:
            lines.append(f"{item.quantity} × {item.display_name}")
        lines.append("")
    lines.extend(
        [
            "Comments",
            draft.comments or "None",
            "",
            "Signatures",
            f"User: {'Captured' if draft.user_signature_kind else 'Missing'}",
            f"IT: {'Captured' if draft.it_signature_kind else 'Missing'}",
        ]
    )
    if draft.return_without_supply:
        lines.extend(["", "Return without recorded supply"])
    return "\n".join(line for line in lines if line is not None)


def validate_draft(draft: HandoverDraft) -> None:
    if draft.event_type not in {SUPPLY, RETURN}:
        raise HandoverValidationError("Event type must be SUPPLY or RETURN.")
    if not draft.employee.display_name.strip():
        raise HandoverValidationError("Select or enter an employee.")
    if not draft.items:
        raise HandoverValidationError("Add at least one asset or material.")
    for item in draft.items:
        if item.quantity < 1:
            raise HandoverValidationError("Quantity must be at least 1.")
        if not item.display_name.strip():
            raise HandoverValidationError("Every item needs a name.")
    if not draft.user_signature_kind:
        raise HandoverValidationError("Capture the user signature.")
    if not draft.it_signature_kind:
        raise HandoverValidationError("Capture the IT signature.")


def _signature_image_valid(image: QImage | None) -> bool:
    if image is None or image.isNull():
        return False
    return image.width() > 0 and image.height() > 0


def validate_signature_evidence(
    draft: HandoverDraft,
    *,
    user_signature: QImage | None,
    it_signature: QImage | None,
) -> None:
    """Require real signature images when kinds claim a capture was made."""

    validate_draft(draft)
    if draft.user_signature_kind and not _signature_image_valid(user_signature):
        raise HandoverValidationError("Capture the user signature before saving.")
    if draft.it_signature_kind and not _signature_image_valid(it_signature):
        raise HandoverValidationError("Capture the IT signature before saving.")


class AssetHandoverService:
    def __init__(
        self,
        store: AssetHandoverStore,
        pdf_directory: Path,
        *,
        pdf_writer: PdfWriter = write_handover_pdf,
        activity_log: Path | None = None,
    ) -> None:
        self.store = store
        self.pdf_directory = pdf_directory
        self.pdf_directory.mkdir(parents=True, exist_ok=True)
        self._pdf_writer = pdf_writer
        self._activity_log = activity_log

    def record(
        self,
        draft: HandoverDraft,
        *,
        user_signature: QImage | None,
        it_signature: QImage | None,
        now: str | None = None,
        event_id: str | None = None,
    ) -> HandoverEvent:
        validate_signature_evidence(
            draft,
            user_signature=user_signature,
            it_signature=it_signature,
        )
        created_at = now or utc_now_iso()
        identifier = event_id or str(uuid4())
        related = _related_supply_id(draft)
        items = tuple(
            _materialize_item(identifier, item) for item in draft.items
        )
        event = HandoverEvent(
            event_id=identifier,
            event_type=draft.event_type,
            created_at=created_at,
            tenant_id=draft.tenant_id,
            operator_object_id=draft.operator_object_id,
            operator_upn=draft.operator_upn,
            operator_display_name=draft.operator_display_name,
            employee_object_id=draft.employee.object_id,
            employee_display_name=draft.employee.display_name.strip(),
            employee_upn=draft.employee.upn,
            department=draft.employee.department,
            company=draft.employee.company,
            job_title=draft.employee.job_title,
            related_supply_event_id=related,
            comments=draft.comments.strip(),
            items=items,
            return_without_supply=draft.return_without_supply,
            user_signature_kind=draft.user_signature_kind,
            it_signature_kind=draft.it_signature_kind,
        )
        connection = self.store.connect()
        tmp_pdf = self.pdf_directory / f".{event.event_id}.tmp.pdf"
        final_pdf: Path | None = None
        final_pdf_created = False
        digest: str | None = None

        def _abort_transaction() -> None:
            """Best-effort cleanup; SQLite and filesystem are not one transaction."""
            connection.rollback()
            _unlink(tmp_pdf)
            if final_pdf_created and final_pdf is not None:
                _unlink(final_pdf)

        try:
            connection.execute("BEGIN IMMEDIATE")
            if event.event_type == RETURN:
                self._assert_returnable(connection, event.items)
            self.store.insert_pending_event(connection, event)
            try:
                self._pdf_writer(
                    tmp_pdf,
                    event,
                    user_signature=user_signature,
                    it_signature=it_signature,
                )
                if not tmp_pdf.exists() or tmp_pdf.stat().st_size == 0:
                    raise DocumentGenerationError(
                        "PDF generation produced an empty document."
                    )
                digest = sha256_file(tmp_pdf)
                final_pdf = allocate_pdf_path(self.pdf_directory, event)
                tmp_pdf.replace(final_pdf)
                final_pdf_created = True
            except DocumentGenerationError:
                _abort_transaction()
                raise
            except Exception as error:
                _abort_transaction()
                raise DocumentGenerationError(
                    "PDF generation failed; the handover event was not saved."
                ) from error
            try:
                self.store.finalize_document(
                    connection,
                    event.event_id,
                    pdf_path=final_pdf,
                    sha256=digest,
                )
                connection.commit()
            except Exception:
                _abort_transaction()
                raise
        except DocumentGenerationError:
            raise
        except AlreadyReturnedError:
            _abort_transaction()
            raise
        except Exception:
            _abort_transaction()
            raise
        finally:
            connection.close()
            _unlink(tmp_pdf)

        recorded = self.store.get_event(event.event_id)
        if recorded is None or recorded.document_status != DOCUMENT_GENERATED:
            raise DocumentGenerationError(
                "The handover event was not stored with a generated PDF."
            )
        self._log_activity(recorded)
        return recorded

    def _assert_returnable(self, connection, items: tuple[HandoverItem, ...]) -> None:
        requested: dict[str, int] = {}
        for item in items:
            source = item.source_supply_item_id
            if not source:
                continue
            requested[source] = requested.get(source, 0) + item.quantity
        for source, quantity in requested.items():
            row = connection.execute(
                "SELECT quantity FROM handover_items WHERE item_id = ?",
                (source,),
            ).fetchone()
            if row is None:
                raise AlreadyReturnedError(
                    "That item is no longer outstanding and cannot be returned again."
                )
            leftover = int(row["quantity"]) - self.store.returned_quantity_for_connection(
                connection, source
            )
            if leftover < quantity:
                raise AlreadyReturnedError(
                    "That item is no longer outstanding and cannot be returned again."
                )

    def _log_activity(self, event: HandoverEvent) -> None:
        """Optional JSONL marker; failures must not affect the custody ledger."""

        if self._activity_log is None:
            return
        try:
            self._activity_log.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "kind": "asset_handover",
                "message": "Asset handover record created",
                "event_id": event.event_id,
                "event_type": event.event_type,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            with self._activity_log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload) + "\n")
        except OSError as error:
            logger.warning(
                "Asset handover activity log write failed for event %s: %s",
                event.event_id,
                error,
            )
        except (TypeError, ValueError) as error:
            logger.warning(
                "Asset handover activity log serialization failed for event %s: %s",
                event.event_id,
                error,
            )


def _materialize_item(event_id: str, draft: HandoverItemDraft) -> HandoverItem:
    return HandoverItem(
        item_id=str(uuid4()),
        event_id=event_id,
        item_kind=draft.item_kind,
        display_name=draft.display_name,
        quantity=draft.quantity,
        asset_identifier=draft.asset_identifier,
        serial=draft.serial,
        manufacturer=draft.manufacturer,
        model=draft.model,
        os_name=draft.os_name,
        ownership=draft.ownership,
        assigned_upn=draft.assigned_upn,
        entra_device_id=draft.entra_device_id,
        intune_device_id=draft.intune_device_id,
        condition_note=draft.condition_note,
        metadata=dict(draft.metadata),
        source_supply_item_id=draft.source_supply_item_id,
    )


def _related_supply_id(draft: HandoverDraft) -> str | None:
    if draft.related_supply_event_id:
        return draft.related_supply_event_id
    sources = {
        item.source_supply_event_id
        for item in draft.items
        if item.source_supply_event_id
    }
    if len(sources) == 1:
        return next(iter(sources))
    return None


def _unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        return
