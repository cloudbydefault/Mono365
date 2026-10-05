"""Asset Handover studio: modes, signatures, and Devices hub entry."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.asset_handover.models import (
    EmployeeSnapshot,
    HandoverDraft,
    RETURN,
    SUPPLY,
)
from mono365.asset_handover.outstanding import outstanding_assets
from mono365.asset_handover.store import AssetHandoverStore
from mono365.asset_handover.service import AssetHandoverService, item_accessory, review_text
from mono365.asset_handover.signatures import (
    load_technician_signature,
    save_technician_signature,
)
from mono365.ui.asset_handover_studio import (
    AssetHandoverStudio,
    PAGE_ASSETS,
    PAGE_DETAILS,
    _STATUS_HINT,
)
from mono365.asset_handover.pdf import write_handover_pdf
from mono365.asset_handover.hashing import sha256_file
from pathlib import Path
from mono365.ui.signature_pad import SignaturePad
from mono365.ui.views.devices import DevicesHubPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _signatures() -> tuple[QImage, QImage]:
    user = QImage(48, 24, QImage.Format.Format_ARGB32)
    user.fill(0xFF010203)
    it = QImage(48, 24, QImage.Format.Format_ARGB32)
    it.fill(0xFF040506)
    return user, it


def _record(service: AssetHandoverService, draft: HandoverDraft) -> object:
    user, it = _signatures()
    return service.record(draft, user_signature=user, it_signature=it)


def _employee() -> EmployeeSnapshot:
    return EmployeeSnapshot(
        display_name="Allan Deyoung",
        upn="allan@contoso.com",
        object_id="11111111-1111-4111-8111-111111111111",
    )


def _draft(items, **kwargs) -> HandoverDraft:
    payload = dict(
        event_type=SUPPLY,
        employee=_employee(),
        items=tuple(items),
        comments="",
        user_signature_kind="drawn",
        it_signature_kind="typed",
    )
    payload.update(kwargs)
    return HandoverDraft(**payload)


def _service(tmp_path: Path) -> AssetHandoverService:
    def writer(path: Path, event, **kwargs) -> None:
        path.write_bytes(b"%PDF-1.4 " + event.event_id.encode() + b"\n")

    return AssetHandoverService(
        AssetHandoverStore(tmp_path / "asset_handover.sqlite3"),
        tmp_path / "pdfs",
        pdf_writer=writer,
    )


def _studio(tmp_path: Path) -> AssetHandoverStudio:
    studio = AssetHandoverStudio(
        _service(tmp_path),
        graph=None,
        handover_dir=tmp_path / "asset_handover",
    )
    studio.show()
    return studio


def _draw(pad: SignaturePad) -> None:
    canvas = pad.canvas
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(20, 40),
        QPointF(20, 40),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(80, 70),
        QPointF(80, 70),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(80, 70),
        QPointF(80, 70),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mousePressEvent(press)
    canvas.mouseMoveEvent(move)
    canvas.mouseReleaseEvent(release)


def test_hub_card_describes_handover(qapp) -> None:
    hub = DevicesHubPage()
    labels = [widget.text() for widget in hub.findChildren(QLabel)]
    assert "Devices & Assets" in labels
    assert "Asset Handover" in labels
    assert any(
        "signed PDF records" in text for text in labels
    )


def test_user_signature_capture(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    assert studio.user_pad.has_mark() is False
    _draw(studio.user_pad)
    assert studio.user_pad.has_mark() is True
    assert studio.user_pad.signature_kind() == "drawn"
    image = studio.user_pad.to_image()
    assert isinstance(image, QImage)
    assert image.width() > 0


def test_typed_signature(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio.user_pad.set_typed_text("Allan Deyoung")
    assert studio.user_pad.signature_kind() == "typed"
    assert studio.user_pad.typed_text() == "Allan Deyoung" or studio.user_pad.has_mark()


def test_technician_saved_signature(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio.it_pad.set_typed_text("IT Tech")
    path = save_technician_signature(
        tmp_path / "asset_handover",
        studio.it_pad.to_image(),
    )
    assert path.exists()
    loaded = load_technician_signature(tmp_path / "asset_handover")
    assert loaded is not None
    studio.it_pad.clear()
    assert studio.it_pad.has_mark() is False
    studio._apply_saved_it()
    assert studio.it_pad.has_mark() is True
    assert studio.it_pad.signature_kind() == "saved"


def test_user_signature_not_reused_automatically(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio.set_employee(
        EmployeeSnapshot(display_name="Allan Deyoung", upn="allan@contoso.com")
    )
    studio.user_pad.set_typed_text("Allan")
    studio.it_pad.set_typed_text("IT")
    assert studio.user_pad.has_mark()
    studio.set_employee(
        EmployeeSnapshot(display_name="Irvin Sayers", upn="irvin@contoso.com")
    )
    assert studio.user_pad.has_mark() is False
    assert studio.it_pad.has_mark() is True


def test_supply_and_return_modes(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    assert studio.mode == SUPPLY
    studio.set_mode(RETURN)
    assert studio.mode == RETURN
    assert studio._unrecorded.text() == "Return without recorded supply"


def test_partial_return_quantity_ui(tmp_path: Path, qapp) -> None:
    service = _service(tmp_path)
    _record(
        service,
        _draft((item_accessory("Charger", quantity=2),)),
    )

    studio = _studio(tmp_path)
    studio.set_employee(_employee())
    studio.set_mode(RETURN)
    studio._reload_outstanding()
    assert len(studio._outstanding) == 1

    check = studio._outstanding_table.item(0, 0)
    assert check is not None
    check.setCheckState(Qt.CheckState.Checked)
    spin = studio._outstanding_table.cellWidget(0, 5)
    assert spin is not None
    assert spin.maximum() == 2
    spin.setValue(1)
    assert spin.isEnabled() is True

    studio._collect_return_selection()
    assert len(studio.selected_items) == 1
    assert studio.selected_items[0].quantity == 1

    studio.user_pad.set_typed_text("Allan")
    studio.it_pad.set_typed_text("IT")
    _record(
        service,
        HandoverDraft(
            event_type=RETURN,
            employee=_employee(),
            items=studio.selected_items,
            comments="Partial return",
            user_signature_kind="typed",
            it_signature_kind="typed",
        ),
    )

    remaining = outstanding_assets(service.store)
    assert len(remaining) == 1
    assert remaining[0].display_name == "Charger"
    assert remaining[0].quantity_remaining == 1

    studio._reload_outstanding()
    check = studio._outstanding_table.item(0, 0)
    check.setCheckState(Qt.CheckState.Checked)
    spin = studio._outstanding_table.cellWidget(0, 5)
    assert spin.maximum() == 1
    spin.setValue(1)
    studio._collect_return_selection()
    studio.user_pad.set_typed_text("Allan")
    studio.it_pad.set_typed_text("IT")
    _record(
        service,
        HandoverDraft(
            event_type=RETURN,
            employee=_employee(),
            items=studio.selected_items,
            comments="Final return",
            user_signature_kind="typed",
            it_signature_kind="typed",
        ),
    )
    assert outstanding_assets(service.store) == ()


def test_stale_manual_asset_error_clears(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio.set_employee(_employee())
    studio._wizard.setCurrentIndex(PAGE_ASSETS)
    studio._add_manual_asset()
    assert "Enter an asset type" in studio._status.text()
    studio._manual_type.setText("Monitor")
    assert studio._status.text() == _STATUS_HINT
    studio._go_next()
    assert studio._status.text() == _STATUS_HINT


def test_accessory_only_supply_review_and_pdf(tmp_path: Path, qapp) -> None:
    service = AssetHandoverService(
        AssetHandoverStore(tmp_path / "asset_handover.sqlite3"),
        tmp_path / "pdfs",
        pdf_writer=write_handover_pdf,
    )
    studio = AssetHandoverStudio(
        service,
        graph=None,
        handover_dir=tmp_path / "asset_handover",
    )
    studio.show()
    studio.set_employee(_employee())
    badge = next(spin for spin, name in studio._accessory_rows if name == "Badge")
    badge.setValue(1)
    charger = next(spin for spin, name in studio._accessory_rows if name == "Charger")
    charger.setValue(1)
    studio.user_pad.set_typed_text("Adele Vance")
    studio.it_pad.set_typed_text("IT Tech")
    draft = studio.current_draft()
    text = review_text(draft)
    assert "Accessories" in text
    assert "1 × Badge" in text
    assert "1 × Charger" in text
    assert "Serial:" not in text
    user, it = _signatures()
    event = service.record(
        draft,
        user_signature=user,
        it_signature=it,
    )
    assert event.document_status == "generated"
    assert Path(event.generated_pdf_path).exists()
    assert event.document_sha256 == sha256_file(Path(event.generated_pdf_path))


def test_accessory_only_supply_return_outstanding_flow(tmp_path: Path, qapp) -> None:
    service = _service(tmp_path)
    _record(
        service,
        _draft(
            (
                item_accessory("Charger", quantity=2),
                item_accessory("Badge", quantity=1),
            )
        ),
    )
    studio = AssetHandoverStudio(service, graph=None, handover_dir=tmp_path / "asset_handover")
    studio.set_employee(_employee())
    studio.set_mode(RETURN)
    studio._reload_outstanding()
    assert len(studio._outstanding) == 2

    check = studio._outstanding_table.item(0, 0)
    charger_row = next(
        index
        for index, asset in enumerate(studio._outstanding)
        if asset.display_name == "Charger"
    )
    check = studio._outstanding_table.item(charger_row, 0)
    check.setCheckState(Qt.CheckState.Checked)
    spin = studio._outstanding_table.cellWidget(charger_row, 5)
    spin.setValue(1)
    studio._collect_return_selection()
    _record(
        service,
        HandoverDraft(
            event_type=RETURN,
            employee=_employee(),
            items=studio.selected_items,
            comments="",
            user_signature_kind="typed",
            it_signature_kind="typed",
        ),
    )
    remaining = outstanding_assets(service.store)
    assert len(remaining) == 2
    by_name = {row.display_name: row.quantity_remaining for row in remaining}
    assert by_name["Charger"] == 1
    assert by_name["Badge"] == 1

    studio._reload_outstanding()
    for row, asset in enumerate(studio._outstanding):
        item = studio._outstanding_table.item(row, 0)
        item.setCheckState(Qt.CheckState.Checked)
        spin = studio._outstanding_table.cellWidget(row, 5)
        spin.setValue(asset.quantity_remaining)
    studio._collect_return_selection()
    _record(
        service,
        HandoverDraft(
            event_type=RETURN,
            employee=_employee(),
            items=studio.selected_items,
            comments="",
            user_signature_kind="typed",
            it_signature_kind="typed",
        ),
    )
    assert outstanding_assets(service.store) == ()


def test_empty_handover_blocked_at_details(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio.set_employee(_employee())
    studio._wizard.setCurrentIndex(PAGE_DETAILS)
    assert studio._draft_items_preview() == []
    studio._go_next()
    assert "Add at least one asset or material." in studio._status.text()


def test_manual_fallback_fields_available_without_graph(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio._name_input.setText("Manual User")
    studio._upn_input.setText("manual@contoso.com")
    studio.add_item(item_accessory("Headset"))
    draft = studio.current_draft()
    assert draft.employee.display_name == "Manual User"
    assert draft.items[0].display_name == "Headset"
