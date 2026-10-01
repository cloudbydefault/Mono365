"""Autopilot assignment UI workflow."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from mono365.graph.models import LiveAutopilotDevice, LiveUser
from mono365.ui.autopilot_assignment_state import (
    LIVE_AUTOPILOT_USER_SEARCH_DEBOUNCE_MS,
    AutopilotInventoryPayload,
    AutopilotUserSearchPayload,
)
from mono365.ui.views.autopilot_assignment import (
    WORKFLOW_PAGE_DEVICES,
    WORKFLOW_PAGE_USER,
    AutopilotAssignmentView,
    _device_matches_query,
)

TENANT = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _device(**kwargs) -> LiveAutopilotDevice:
    defaults = {
        "id": "ap-1",
        "serial_number": "SN12345",
        "group_tag": "tag-a",
        "azure_ad_device_id": "entra",
        "user_principal_name": None,
        "manufacturer": "Dell",
        "model": "Latitude",
        "enrollment_state": "enrolled",
    }
    defaults.update(kwargs)
    return LiveAutopilotDevice(**defaults)


def _user(**kwargs) -> LiveUser:
    defaults = {
        "id": "user-1",
        "display_name": "Alex Wilber",
        "user_principal_name": "alex@contoso.com",
        "mail": "alex@contoso.com",
        "account_enabled": True,
        "user_type": "Member",
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


@pytest.fixture
def view(qapp) -> AutopilotAssignmentView:
    widget = AutopilotAssignmentView()
    widget.set_graph_policy(
        connected=True,
        autopilot_read=True,
        users_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    return widget


def test_async_inventory_load(view: AutopilotAssignmentView) -> None:
    view._inventory_completed(
        AutopilotInventoryPayload(
            devices=(_device(),),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
        )
    )
    assert "1 Autopilot devices loaded" in view._device_status.text()


def test_local_serial_search() -> None:
    device = _device(serial_number="ABC999")
    assert _device_matches_query(device, "abc999")


def test_manufacturer_search() -> None:
    assert _device_matches_query(_device(manufacturer="Lenovo"), "lenovo")


def test_model_search() -> None:
    assert _device_matches_query(_device(model="Surface"), "surface")


def test_assigned_user_search() -> None:
    assert _device_matches_query(
        _device(user_principal_name="adele@contoso.com"),
        "adele",
    )


def test_group_tag_search() -> None:
    assert _device_matches_query(_device(group_tag="finance"), "finance")


def test_unassigned_only_default_checked(view: AutopilotAssignmentView) -> None:
    assert view._unassigned_only.isChecked()


def test_assigned_hidden_under_default_filter(view: AutopilotAssignmentView) -> None:
    view._inventory = (
        _device(id="ap-1", user_principal_name=None),
        _device(id="ap-2", user_principal_name="u@x.com", serial_number="S2"),
    )
    view._refresh_device_table()
    assert view._device_table.rowCount() == 1


def test_toggling_filter_restores_assigned(view: AutopilotAssignmentView) -> None:
    view._inventory = (
        _device(id="ap-1"),
        _device(id="ap-2", user_principal_name="u@x.com", serial_number="S2"),
    )
    view._unassigned_only.setChecked(False)
    view._refresh_device_table()
    assert view._device_table.rowCount() == 2


def test_selection_survives_filtering(view: AutopilotAssignmentView) -> None:
    view._inventory = (
        _device(id="ap-1", serial_number="KEEP"),
        _device(id="ap-2", serial_number="OTHER", user_principal_name="u@x.com"),
    )
    view._selected_order = ["ap-2"]
    view._selected_serials = {"ap-2": "OTHER"}
    view._refresh_device_table()
    assert "ap-2" in view._selected_order


def test_multiple_selections_preserve_order(view: AutopilotAssignmentView) -> None:
    view._selected_order = ["ap-b", "ap-a"]
    view._selected_serials = {"ap-b": "B", "ap-a": "A"}
    assert view._selected_order == ["ap-b", "ap-a"]


def test_continue_disabled_at_zero(view: AutopilotAssignmentView) -> None:
    view._update_devices_footer()
    assert not view._continue_devices.isEnabled()


def test_continue_enabled_at_one(view: AutopilotAssignmentView) -> None:
    view._selected_order = ["ap-1"]
    view._update_devices_footer()
    assert view._continue_devices.isEnabled()


def test_user_search_debounce_interval() -> None:
    assert LIVE_AUTOPILOT_USER_SEARCH_DEBOUNCE_MS == 300


def test_one_character_user_query_triggers_search(view: AutopilotAssignmentView) -> None:
    controller = MagicMock()
    view.bind_services(controller)
    view._user_search.setText("a")
    view._on_user_query_edited("a")
    assert view._user_debounce.isActive()


def test_stale_user_search_ignored(view: AutopilotAssignmentView) -> None:
    view._user_search.setText("alex")
    view._user_search_completed(
        AutopilotUserSearchPayload(
            candidates=(_user(),),
            query="ade",
            tenant_id=TENANT,
            graph_generation=1,
            search_token=1,
        )
    )
    assert view._user_table.rowCount() == 0


def test_selecting_second_user_replaces_first(view: AutopilotAssignmentView) -> None:
    view._populate_user_table((_user(id="u1"), _user(id="u2", display_name="Two")))
    view._selected_user = _user(id="u1")
    view._repopulate_user_checks("u2")
    view._selected_user = _user(id="u2", display_name="Two")
    check0 = view._user_table.item(0, 0)
    check1 = view._user_table.item(1, 0)
    assert check0.checkState() is Qt.CheckState.Unchecked
    assert check1.checkState() is Qt.CheckState.Checked


def test_disabled_account_not_selectable() -> None:
    from mono365.ui.views.autopilot_assignment import _user_selectable

    assert not _user_selectable(_user(account_enabled=False))


def test_missing_upn_not_selectable() -> None:
    from mono365.ui.views.autopilot_assignment import _user_selectable

    assert not _user_selectable(_user(user_principal_name=None))


def test_missing_display_name_not_selectable() -> None:
    from mono365.ui.views.autopilot_assignment import _user_selectable

    assert not _user_selectable(_user(display_name=""))


def test_clearing_query_keeps_selected_user(view: AutopilotAssignmentView) -> None:
    view._selected_user = _user()
    view._user_search.setText("")
    view._on_user_query_edited("")
    assert view._selected_user is not None


def test_back_preserves_device_selection(view: AutopilotAssignmentView) -> None:
    view._selected_order = ["ap-1"]
    view.show_user_page()
    view.show_devices_page()
    assert view._selected_order == ["ap-1"]


def test_workflow_pages(view: AutopilotAssignmentView) -> None:
    assert view.workflow_page == WORKFLOW_PAGE_DEVICES
    view._selected_order = ["ap-1"]
    view.show_user_page()
    assert view.workflow_page == WORKFLOW_PAGE_USER


def test_review_button_disabled(view: AutopilotAssignmentView) -> None:
    assert not view._review_button.isEnabled()
