"""Autopilot cleanup UI safety."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.actions.autopilot_cleanup import (
    AutopilotCleanupCandidate,
    AutopilotCleanupEligibility,
)
from mono365.ui.autopilot_cleanup_state import AutopilotCleanupPayload
from mono365.ui.views.autopilot_cleanup import AutopilotCleanupView
from mono365.ui.views.devices import DevicesView
from mono365.ui.current_data_state import CurrentDataController
from mono365.current_data.service import CurrentDataService
from mono365.targets.selection import TargetSelectionStore

TENANT = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _candidate(**kwargs) -> AutopilotCleanupCandidate:
    defaults = {
        "autopilot_id": "ap-1",
        "serial_number": "SN123",
        "manufacturer": "Dell",
        "model": "Latitude",
        "group_tag": None,
        "user_principal_name": None,
        "enrollment_state": None,
        "last_contacted_date_time": None,
        "managed_device_id": None,
        "eligibility": AutopilotCleanupEligibility.ELIGIBLE,
        "warnings": (),
    }
    defaults.update(kwargs)
    return AutopilotCleanupCandidate(**defaults)


@pytest.fixture
def view(qapp) -> AutopilotCleanupView:
    widget = AutopilotCleanupView()
    widget.set_graph_policy(
        connected=True,
        autopilot_read=True,
        intune_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    return widget


def test_warning_banner_present(view: AutopilotCleanupView) -> None:
    from PyQt6.QtWidgets import QLabel

    labels = [w.text() for w in view.findChildren(QLabel)]
    assert any("does not delete Intune or Entra" in text for text in labels)
    assert any("must be removed from" in text for text in labels)


def test_review_disabled(view: AutopilotCleanupView) -> None:
    assert not view._review.isEnabled()


def test_review_enabled_only_for_eligible_selection(view: AutopilotCleanupView) -> None:
    view._inventory_completed(
        AutopilotCleanupPayload(
            candidates=(
                _candidate(autopilot_id="ap-ok"),
                _candidate(
                    autopilot_id="ap-block",
                    eligibility=AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT,
                ),
            ),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
        )
    )
    assert not view._review.isEnabled()
    view._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert view._review.isEnabled()
    assert view._selected_order == ["ap-ok"]


def test_no_select_all_button(view: AutopilotCleanupView) -> None:
    labels = [b.text().casefold() for b in view.findChildren(QPushButton)]
    assert not any("select all" in text for text in labels)


def test_blocked_row_shows_dash(view: AutopilotCleanupView) -> None:
    view._inventory_completed(
        AutopilotCleanupPayload(
            candidates=(
                _candidate(
                    eligibility=AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT
                ),
            ),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
        )
    )
    assert view._table.item(0, 0).text() == "—"


def test_exact_autopilot_id_selection_survives_filter(view: AutopilotCleanupView) -> None:
    view._inventory_completed(
        AutopilotCleanupPayload(
            candidates=(
                _candidate(autopilot_id="ap-keep", serial_number="KEEP"),
                _candidate(autopilot_id="ap-other", serial_number="OTHER"),
            ),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
        )
    )
    view._selected_order = ["ap-keep"]
    view._search.setText("other")
    view._refresh_table()
    assert view._selected_order == ["ap-keep"]
    view._search.setText("")
    view._refresh_table()
    check = view._table.item(0, 0)
    assert check.checkState() is Qt.CheckState.Checked


def test_opens_from_hub_and_back(qapp) -> None:
    devices = DevicesView(
        CurrentDataController(CurrentDataService()),
        TargetSelectionStore(),
    )
    devices.open_autopilot_cleanup()
    assert devices._stack.currentWidget() is devices.autopilot_cleanup_view
    devices.autopilot_cleanup_view.back_requested.emit()
    assert devices._stack.currentWidget() is devices._hub


def test_no_direct_destructive_command() -> None:
    from pathlib import Path

    text = Path("mono365/ui/main_window.py").read_text(encoding="utf-8")
    assert "action.delete_autopilot_now" not in text
    assert 'command_id="devices.autopilot_cleanup"' in text
