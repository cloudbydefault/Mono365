"""Accessory quantity draft rules for Asset Handover."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.asset_handover.accessories import build_accessory_drafts
from mono365.asset_handover.catalog import OTHER_ACCESSORY, PREDEFINED_ACCESSORIES
from mono365.asset_handover.models import HandoverValidationError
from mono365.ui.asset_handover_studio import AssetHandoverStudio, _STATUS_HINT


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_predefined_accessory_spinboxes_default_to_zero(qapp, tmp_path) -> None:
    from tests.test_asset_handover_studio_ui import _studio

    studio = _studio(tmp_path)
    for spin, name in studio._accessory_rows:
        if name == OTHER_ACCESSORY:
            continue
        assert spin.minimum() == 0
        assert spin.maximum() == 99
        assert spin.value() == 0


def test_qty_zero_accessory_not_included() -> None:
    quantities = {name: 0 for name in PREDEFINED_ACCESSORIES}
    assert build_accessory_drafts(quantities) == []


def test_qty_one_without_checkbox_state() -> None:
    drafts = build_accessory_drafts({"Charger": 1})
    assert len(drafts) == 1
    assert drafts[0].display_name == "Charger"
    assert drafts[0].quantity == 1


def test_qty_greater_than_one_preserved() -> None:
    drafts = build_accessory_drafts({"Charger": 3})
    assert drafts[0].quantity == 3


def test_other_qty_zero_ignored() -> None:
    drafts = build_accessory_drafts({OTHER_ACCESSORY: 0}, other_text="Cable")
    assert drafts == []


def test_other_qty_positive_blank_text_blocked() -> None:
    with pytest.raises(HandoverValidationError, match="description for Other"):
        build_accessory_drafts({OTHER_ACCESSORY: 1}, other_text="  ")


def test_other_qty_positive_with_description_succeeds() -> None:
    drafts = build_accessory_drafts({OTHER_ACCESSORY: 2}, other_text="USB-C hub")
    assert len(drafts) == 1
    assert drafts[0].quantity == 2
    assert drafts[0].display_name == "USB-C hub"


def test_studio_supply_accessory_drafts_use_quantities(qapp, tmp_path) -> None:
    from tests.test_asset_handover_studio_ui import _studio

    studio = _studio(tmp_path)
    charger = next(spin for spin, name in studio._accessory_rows if name == "Charger")
    charger.setValue(2)
    drafts = studio._supply_accessory_drafts()
    assert len(drafts) == 1
    assert drafts[0].quantity == 2
