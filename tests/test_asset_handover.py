"""Asset Handover custody ledger, outstanding tracking, PDF, and Graph safety."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication

from mono365.asset_handover.filenames import allocate_pdf_path, pdf_basename
from mono365.asset_handover.hashing import sha256_file
from mono365.asset_handover.models import (
    ACCESSORY,
    AlreadyReturnedError,
    DEVICE,
    DOCUMENT_GENERATED,
    DocumentGenerationError,
    EmployeeSnapshot,
    HandoverDraft,
    HandoverItemDraft,
    HandoverValidationError,
    MANUAL,
    RETURN,
    SUPPLY,
)
from mono365.asset_handover.outstanding import outstanding_assets, outstanding_summaries
from mono365.asset_handover.pdf import write_handover_pdf
from mono365.asset_handover.search import GraphUnavailable, search_employees
from mono365.asset_handover.service import (
    AssetHandoverService,
    item_accessory,
    item_from_intune_device,
    item_manual,
    validate_signature_evidence,
)
from mono365.asset_handover.store import SCHEMA_VERSION, AssetHandoverStore
from mono365.core.paths import AppPaths
from mono365.graph.devices import GraphDevices
from mono365.graph.models import LiveManagedDevice, LiveUser
from urllib.parse import unquote
from unittest.mock import patch

from tests.test_graph_devices_search import RecordingClient, _managed_row


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _employee(**overrides) -> EmployeeSnapshot:
    payload = dict(
        display_name="Allan Deyoung",
        upn="allan@contoso.com",
        object_id="11111111-1111-4111-8111-111111111111",
        department="IT",
        company="Contoso",
        job_title="Analyst",
        resolved_from_graph=True,
    )
    payload.update(overrides)
    return EmployeeSnapshot(**payload)


def _device(**overrides) -> LiveManagedDevice:
    payload = dict(
        id="intune-1",
        device_name="MacBook Pro 14",
        azure_ad_device_id="entra-1",
        serial_number="C02XXXXX",
        user_principal_name="allan@contoso.com",
        operating_system="macOS",
        compliance_state="compliant",
        owner_type="company",
        last_sync="2026-10-01",
        model="MacBook Pro",
        manufacturer="Apple",
        os_version="15.0",
    )
    payload.update(overrides)
    return LiveManagedDevice(**payload)


def _stub_pdf(path: Path, event, **kwargs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4 stub " + event.event_id.encode("utf-8") + b"\n")


def _service(tmp_path: Path, *, writer=_stub_pdf) -> AssetHandoverService:
    store = AssetHandoverStore(tmp_path / "asset_handover.sqlite3")
    return AssetHandoverService(
        store,
        tmp_path / "pdfs",
        pdf_writer=writer,
        activity_log=tmp_path / "activity.jsonl",
    )


def _draft(items, *, event_type=SUPPLY, employee=None, **kwargs) -> HandoverDraft:
    payload = dict(
        event_type=event_type,
        employee=employee or _employee(),
        items=tuple(items),
        comments="New starter equipment.",
        tenant_id="tenant-1",
        operator_object_id="op-1",
        operator_upn="it@contoso.com",
        operator_display_name="IT Tech",
        user_signature_kind="drawn",
        it_signature_kind="typed",
    )
    payload.update(kwargs)
    return HandoverDraft(**payload)


def _signatures() -> tuple[QImage, QImage]:
    user = QImage(48, 24, QImage.Format.Format_ARGB32)
    user.fill(0xFF010203)
    it = QImage(48, 24, QImage.Format.Format_ARGB32)
    it.fill(0xFF040506)
    return user, it


def _record(service: AssetHandoverService, draft: HandoverDraft, **kwargs) -> object:
    user, it = _signatures()
    return service.record(
        draft,
        user_signature=kwargs.pop("user_signature", user),
        it_signature=kwargs.pop("it_signature", it),
        **kwargs,
    )


def test_bootstrap_creates_schema(tmp_path: Path) -> None:
    store = AssetHandoverStore(tmp_path / "asset_handover.sqlite3")
    assert store.path.exists()
    assert store.schema_version() == SCHEMA_VERSION
    assert store.list_events() == ()


def test_app_paths_handover_database(tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "Mono365")
    assert paths.asset_handover_database == tmp_path / "Mono365" / "asset_handover.sqlite3"
    assert paths.asset_handover_dir == tmp_path / "Mono365" / "asset_handover"


def test_supply_one_device(tmp_path: Path) -> None:
    service = _service(tmp_path)
    event = _record(service, 
        _draft((item_from_intune_device(_device()),))
    )
    assert event.event_type == SUPPLY
    assert event.document_status == DOCUMENT_GENERATED
    assert len(event.items) == 1
    assert event.items[0].serial == "C02XXXXX"
    assert event.items[0].intune_device_id == "intune-1"
    remaining = outstanding_assets(service.store, employee_upn="allan@contoso.com")
    assert len(remaining) == 1
    assert remaining[0].serial == "C02XXXXX"


def test_supply_multiple_devices(tmp_path: Path) -> None:
    service = _service(tmp_path)
    event = _record(service, 
        _draft(
            (
                item_from_intune_device(_device()),
                item_from_intune_device(
                    _device(id="intune-2", device_name="LT12345", serial_number="LT12345")
                ),
            )
        )
    )
    assert len(event.devices()) == 2
    assert len(outstanding_assets(service.store)) == 2


def test_completely_empty_handover_blocked(tmp_path: Path) -> None:
    service = _service(tmp_path)
    user, it = _signatures()
    with pytest.raises(HandoverValidationError, match="at least one"):
        service.record(
            _draft(tuple()),
            user_signature=user,
            it_signature=it,
        )


def test_accessories_only_supply_pdf(tmp_path: Path, qapp) -> None:
    service = AssetHandoverService(
        AssetHandoverStore(tmp_path / "asset_handover.sqlite3"),
        tmp_path / "pdfs",
        pdf_writer=write_handover_pdf,
    )
    user, it = _signatures()
    event = service.record(
        _draft(
            (
                item_accessory("Charger", quantity=1),
                item_accessory("Badge", quantity=1),
            )
        ),
        user_signature=user,
        it_signature=it,
    )
    assert event.document_status == DOCUMENT_GENERATED
    assert Path(event.generated_pdf_path).exists()


def test_accessories_only_supply(tmp_path: Path) -> None:
    service = _service(tmp_path)
    event = _record(
        service,
        _draft(
            (
                item_accessory("Charger", quantity=1),
                item_accessory("Dock", quantity=1),
                item_accessory("Backpack", quantity=1),
            )
        ),
    )
    assert event.devices() == ()
    assert len(event.accessories()) == 3
    assert {item.display_name for item in event.accessories()} == {
        "Charger",
        "Dock",
        "Backpack",
    }


def test_manual_asset_supply(tmp_path: Path) -> None:
    service = _service(tmp_path)
    event = _record(service, 
        _draft(
            (
                item_manual(
                    asset_type="YubiKey",
                    serial="YK-99",
                    description="YubiKey 5 NFC",
                ),
            )
        )
    )
    item = event.items[0]
    assert item.item_kind == MANUAL
    assert item.serial == "YK-99"
    assert item.display_name == "YubiKey 5 NFC"


def test_supply_persists_immutable_snapshot(tmp_path: Path) -> None:
    service = _service(tmp_path)
    live = _device(device_name="MacBook Pro 14", model="MacBook Pro")
    event = _record(service, 
        _draft((item_from_intune_device(live),))
    )
    live.device_name  # snapshot already captured; later Graph changes cannot rewrite it
    loaded = service.store.get_event(event.event_id)
    assert loaded is not None
    item = loaded.items[0]
    assert item.display_name == "MacBook Pro 14"
    assert item.serial == "C02XXXXX"
    assert item.manufacturer == "Apple"
    assert item.model == "MacBook Pro"
    assert item.metadata["intune_device_id"] == "intune-1"
    assert item.metadata["device_name"] == "MacBook Pro 14"


def test_return_previously_supplied_device(tmp_path: Path) -> None:
    service = _service(tmp_path)
    supplied = _record(service, 
        _draft((item_from_intune_device(_device()),))
    )
    source = supplied.items[0]
    returned = _record(service, 
        _draft(
            (
                HandoverItemDraft(
                    item_kind=DEVICE,
                    display_name=source.display_name,
                    serial=source.serial,
                    intune_device_id=source.intune_device_id,
                    source_supply_item_id=source.item_id,
                    source_supply_event_id=supplied.event_id,
                    metadata=dict(source.metadata),
                ),
            ),
            event_type=RETURN,
            comments="Returned in good condition.",
        )
    )
    assert returned.event_type == RETURN
    assert returned.related_supply_event_id == supplied.event_id
    assert returned.items[0].source_supply_item_id == source.item_id
    assert outstanding_assets(service.store) == ()
    original = service.store.get_event(supplied.event_id)
    assert original is not None
    assert original.event_type == SUPPLY
    assert original.items[0].serial == "C02XXXXX"


def test_partial_return_leaves_remaining_outstanding(tmp_path: Path) -> None:
    service = _service(tmp_path)
    supplied = _record(service, 
        _draft(
            (
                item_accessory("Charger", quantity=2),
                item_accessory("Badge", quantity=1),
            )
        )
    )
    charger = next(item for item in supplied.items if item.display_name == "Charger")
    _record(service, 
        _draft(
            (
                HandoverItemDraft(
                    item_kind=ACCESSORY,
                    display_name="Charger",
                    quantity=1,
                    source_supply_item_id=charger.item_id,
                    source_supply_event_id=supplied.event_id,
                ),
            ),
            event_type=RETURN,
            comments="Partial charger return.",
        )
    )
    remaining = outstanding_assets(service.store)
    leftover = {asset.display_name: asset.quantity_remaining for asset in remaining}
    assert leftover["Charger"] == 1
    assert leftover["Badge"] == 1


def test_full_return_clears_outstanding_custody(tmp_path: Path) -> None:
    service = _service(tmp_path)
    supplied = _record(service, 
        _draft(
            (
                item_from_intune_device(_device()),
                item_accessory("Dock"),
            )
        )
    )
    _record(service, 
        _draft(
            tuple(
                HandoverItemDraft(
                    item_kind=item.item_kind,
                    display_name=item.display_name,
                    quantity=item.quantity,
                    serial=item.serial,
                    source_supply_item_id=item.item_id,
                    source_supply_event_id=supplied.event_id,
                )
                for item in supplied.items
            ),
            event_type=RETURN,
        )
    )
    assert outstanding_assets(service.store) == ()
    assert outstanding_summaries(service.store) == ()


def test_return_without_recorded_supply(tmp_path: Path) -> None:
    service = _service(tmp_path)
    event = _record(service, 
        _draft(
            (
                item_manual(
                    asset_type="Monitor",
                    serial="MON-1",
                    description="Dell 27",
                ),
            ),
            event_type=RETURN,
            return_without_supply=True,
            comments="Return without recorded supply",
        )
    )
    assert event.return_without_supply is True
    assert event.items[0].source_supply_item_id is None
    assert outstanding_assets(service.store) == ()


def test_already_returned_item_cannot_return_twice(tmp_path: Path) -> None:
    service = _service(tmp_path)
    supplied = _record(service, 
        _draft((item_from_intune_device(_device()),))
    )
    source = supplied.items[0]
    returning = HandoverItemDraft(
        item_kind=DEVICE,
        display_name=source.display_name,
        serial=source.serial,
        source_supply_item_id=source.item_id,
        source_supply_event_id=supplied.event_id,
    )
    _record(service, 
        _draft((returning,), event_type=RETURN)
    )
    with pytest.raises(AlreadyReturnedError):
        _record(service, 
            _draft((returning,), event_type=RETURN, comments="second try")
        )


def test_history_search_by_employee(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _record(service, 
        _draft((item_from_intune_device(_device()),))
    )
    _record(service, 
        _draft(
            (item_from_intune_device(_device(id="intune-irvin", serial_number="XYZ789")),),
            employee=_employee(
                display_name="Irvin Sayers",
                upn="irvin@contoso.com",
                object_id="22222222-2222-4222-8222-222222222222",
            ),
        )
    )
    hits = service.store.search_history("Allan")
    assert len(hits) == 1
    assert hits[0].employee_display_name == "Allan Deyoung"


def test_history_search_by_serial(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _record(service, 
        _draft((item_from_intune_device(_device()),))
    )
    hits = service.store.search_history("C02XXXXX")
    assert len(hits) == 1
    assert hits[0].items[0].serial == "C02XXXXX"


def test_pdf_generated_and_hash_stored(tmp_path: Path, qapp) -> None:
    service = AssetHandoverService(
        AssetHandoverStore(tmp_path / "asset_handover.sqlite3"),
        tmp_path / "pdfs",
        pdf_writer=write_handover_pdf,
    )
    signature = QImage(120, 40, QImage.Format.Format_ARGB32)
    signature.fill(0xFF112233)
    event = _record(service, 
        _draft((item_from_intune_device(_device()),)),
        user_signature=signature,
        it_signature=signature,
    )
    pdf = Path(event.generated_pdf_path)
    assert pdf.exists()
    assert pdf.stat().st_size > 0
    assert event.document_sha256 == sha256_file(pdf)
    assert pdf.name.startswith("20")
    assert "_SUPPLY_Allan-Deyoung_" in pdf.name
    assert pdf_basename(event) == pdf.name or pdf.name.startswith(
        Path(pdf_basename(event)).stem
    )


def test_pdf_generation_failure_does_not_commit_event(tmp_path: Path) -> None:
    def boom(path: Path, event, **kwargs) -> None:
        raise RuntimeError("printer exploded")

    service = _service(tmp_path, writer=boom)
    with pytest.raises(DocumentGenerationError):
        _record(service, 
            _draft((item_from_intune_device(_device()),))
        )
    assert service.store.list_events() == ()
    assert list((tmp_path / "pdfs").glob("*.pdf")) == []


def test_pdf_filename_collision_prevention(tmp_path: Path) -> None:
    event_id = str(uuid4())
    service = _service(tmp_path)
    first = _record(
        service,
        _draft((item_accessory("Keys"),)),
        event_id=event_id,
        now="2026-10-05T09:00:00Z",
    )
    collision = allocate_pdf_path(tmp_path / "pdfs", first)
    assert collision != Path(first.generated_pdf_path)
    assert collision.name.endswith("-2.pdf") or "-2" in collision.name


def test_graph_unavailable_manual_fallback(tmp_path: Path) -> None:
    with pytest.raises(GraphUnavailable):
        search_employees(None, "Allan")
    service = _service(tmp_path)
    event = _record(service, 
        _draft(
            (item_manual(asset_type="Phone", serial="P-1", description="iPhone"),),
            employee=_employee(
                object_id=None,
                resolved_from_graph=False,
                department="Unknown",
            ),
        )
    )
    assert event.employee_object_id is None
    assert event.items[0].item_kind == MANUAL


def test_no_graph_mutation_is_performed() -> None:
    root = Path(__file__).resolve().parents[1] / "mono365" / "asset_handover"
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "GraphMutationClient" not in text
        assert "mutation_client" not in text
        assert ".post(" not in text
        assert ".patch(" not in text
        assert ".delete(" not in text


def test_managed_inventory_search_is_read_only() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = _managed_row(model="ThinkPad")
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ) as fetch:
        matches = devices.search_managed("Think")
    joined = " ".join(unquote(str(call)) for call in fetch.call_args_list)
    assert matches
    assert "startsWith(model,'Think')" in joined
    assert not hasattr(client, "post")


def test_signature_kind_without_user_image_blocked(tmp_path: Path) -> None:
    service = _service(tmp_path)
    user, it = _signatures()
    draft = _draft((item_accessory("Charger"),))
    with pytest.raises(HandoverValidationError, match="user signature"):
        service.record(draft, user_signature=None, it_signature=it)


def test_signature_kind_without_it_image_blocked(tmp_path: Path) -> None:
    service = _service(tmp_path)
    user, it = _signatures()
    draft = _draft((item_accessory("Charger"),))
    with pytest.raises(HandoverValidationError, match="IT signature"):
        service.record(draft, user_signature=user, it_signature=None)


def test_empty_signature_image_blocked(tmp_path: Path) -> None:
    service = _service(tmp_path)
    empty = QImage()
    user, it = _signatures()
    draft = _draft((item_accessory("Charger"),))
    with pytest.raises(HandoverValidationError):
        service.record(draft, user_signature=empty, it_signature=it)
    with pytest.raises(HandoverValidationError):
        service.record(draft, user_signature=user, it_signature=empty)


def test_valid_signatures_allow_record(tmp_path: Path) -> None:
    service = _service(tmp_path)
    event = _record(service, _draft((item_accessory("Charger"),)))
    assert event.document_status == DOCUMENT_GENERATED


def test_finalize_failure_removes_orphan_pdf(tmp_path: Path) -> None:
    service = _service(tmp_path)
    keeper = tmp_path / "pdfs" / "unrelated-keeper.pdf"
    keeper.write_bytes(b"keep")

    def boom(
        connection,
        event_id: str,
        *,
        pdf_path: Path,
        sha256: str,
    ) -> None:
        raise RuntimeError("finalize failed")

    service.store.finalize_document = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="finalize failed"):
        _record(service, _draft((item_accessory("Badge"),)))
    assert service.store.list_events() == ()
    assert keeper.exists()
    assert keeper.read_bytes() == b"keep"
    assert list((tmp_path / "pdfs").glob("*.pdf")) == [keeper]


def test_activity_log_failure_does_not_fail_record(tmp_path: Path) -> None:
    log_marker = tmp_path / "activity.jsonl"
    log_marker.mkdir()
    service = AssetHandoverService(
        AssetHandoverStore(tmp_path / "asset_handover.sqlite3"),
        tmp_path / "pdfs",
        pdf_writer=_stub_pdf,
        activity_log=log_marker,
    )
    event = _record(service, _draft((item_accessory("Charger"),)))
    assert len(service.store.list_events()) == 1
    assert event.document_status == DOCUMENT_GENERATED
    assert event.document_sha256
    assert event.generated_pdf_path
    pdf = Path(event.generated_pdf_path)
    assert pdf.exists()
    assert event.document_sha256 == sha256_file(pdf)


def test_live_user_profile_fields() -> None:
    user = LiveUser(
        id="id-1",
        display_name="Allan Deyoung",
        user_principal_name="allan@contoso.com",
        mail="allan@contoso.com",
        account_enabled=True,
        user_type="Member",
        department="IT",
        company_name="Contoso",
        job_title="Analyst",
    )
    assert user.department == "IT"
    assert user.company_name == "Contoso"
    assert user.job_title == "Analyst"
