"""Asset Handover studio: modes, signatures, and Devices hub entry."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.asset_handover.models import EmployeeSnapshot, RETURN, SUPPLY
from mono365.asset_handover.service import AssetHandoverService, item_accessory
from mono365.asset_handover.signatures import (
    load_technician_signature,
    save_technician_signature,
)
from mono365.asset_handover.store import AssetHandoverStore
from mono365.ui.asset_handover_studio import AssetHandoverStudio
from mono365.ui.signature_pad import SignaturePad
from mono365.ui.views.devices import DevicesHubPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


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


def test_manual_fallback_fields_available_without_graph(tmp_path: Path, qapp) -> None:
    studio = _studio(tmp_path)
    studio._name_input.setText("Manual User")
    studio._upn_input.setText("manual@contoso.com")
    studio.add_item(item_accessory("Headset"))
    draft = studio.current_draft()
    assert draft.employee.display_name == "Manual User"
    assert draft.items[0].display_name == "Headset"
