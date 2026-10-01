"""Intune cleanup UI safety."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.actions.intune_cleanup import (
    IntuneCleanupCandidate,
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
)
from mono365.current_data.service import CurrentDataService
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.intune_cleanup_state import IntuneCleanupPayload
from mono365.ui.views.devices import DevicesView
from mono365.ui.views.intune_cleanup import IntuneCleanupView

TENANT = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _candidate(**kwargs) -> IntuneCleanupCandidate:
    defaults = {
        "managed_device_id": "md-1",
        "device_name": "LAPTOP",
        "serial_number": "SN1",
        "user_principal_name": "u@x.com",
        "operating_system": "Windows",
        "owner_type": "company",
        "enrollment_type": "windowsAzureADJoin",
        "last_sync": "2026-05-01T00:00:00Z",
        "management_state": "managed",
        "azure_ad_device_id": "entra-1",
        "autopilot_id": None,
        "autopilot_inventory_complete": True,
        "effect": IntuneDeleteEffect.RETIRE,
        "eligibility": IntuneCleanupEligibility.ELIGIBLE,
        "warnings": (),
    }
    defaults.update(kwargs)
    return IntuneCleanupCandidate(**defaults)


@pytest.fixture
def view(qapp) -> IntuneCleanupView:
    widget = IntuneCleanupView()
    widget.set_graph_policy(
        connected=True,
        intune_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    widget._show_all.setChecked(True)
    return widget


def test_warning_text_present(view: IntuneCleanupView) -> None:
    from PyQt6.QtWidgets import QLabel

    labels = " ".join(w.text() for w in view.findChildren(QLabel))
    assert "Retire or Wipe" in labels
    assert "not a passive inventory cleanup" in labels


def test_review_disabled(view: IntuneCleanupView) -> None:
    assert not view._review.isEnabled()
    assert view._review.objectName() == "DestructiveAction"


def test_no_select_all(view: IntuneCleanupView) -> None:
    assert not any(
        "select all" in button.text().casefold()
        for button in view.findChildren(QPushButton)
    )


def test_blocked_row_shows_dash(view: IntuneCleanupView) -> None:
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(
                _candidate(
                    eligibility=IntuneCleanupEligibility.BLOCKED_PENDING_ACTION
                ),
            ),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    assert view._table.item(0, 0).text() == "—"


def test_selection_uses_managed_device_id(view: IntuneCleanupView) -> None:
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(
                _candidate(managed_device_id="md-keep", serial_number="KEEP"),
                _candidate(managed_device_id="md-other", serial_number="OTHER"),
            ),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    view._selected_order = ["md-keep"]
    view._search.setText("other")
    view._refresh_table()
    assert view._selected_order == ["md-keep"]


def test_stale_filter_does_not_auto_select(view: IntuneCleanupView) -> None:
    view._show_all.setChecked(False)
    view._stale_days.setValue(90)
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(_candidate(),),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    assert view._selected_order == []


def test_windows_effect_column_says_retire(view: IntuneCleanupView) -> None:
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(_candidate(),),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    assert view._table.item(0, 8).text() == "Retire"


def test_opens_from_hub(qapp) -> None:
    devices = DevicesView(
        CurrentDataController(CurrentDataService()),
        TargetSelectionStore(),
    )
    devices.open_intune_cleanup()
    assert devices._stack.currentWidget() is devices.intune_cleanup_view
    devices.open_device_inventory()
    assert devices._stack.currentWidget() is devices.device_inventory_view
    devices.open_autopilot_assignment()
    assert devices._stack.currentWidget() is devices.autopilot_assignment_view
