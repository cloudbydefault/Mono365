"""Manage group memberships Access UI."""

from __future__ import annotations

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton, QStackedWidget, QTableWidgetItem

from datetime import datetime
from pathlib import Path

from mono365.targets.models import TargetIdentity, TargetType, UserIdentityHints
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.ui.group_management_state import GroupSearchRow
from mono365.ui.views.access import AccessHubPage, AccessView
from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _exchange_row(executable: bool) -> GroupSearchRow:
    return GroupSearchRow(
        group_id="ex-g1",
        display_name="DL",
        status_label="Distribution",
        eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
        supported=True,
        executable_now=executable,
        classification_label=(
            "Exchange-managed · Connect Exchange Online"
            if not executable
            else "Exchange-managed"
        ),
    )


def _graph_row() -> GroupSearchRow:
    return GroupSearchRow(
        group_id="gr-g1",
        display_name="Team",
        status_label="Static",
        eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
        supported=True,
        executable_now=True,
        classification_label="Graph copyable",
    )


def test_access_hub_exposes_manage_group_memberships(qapp) -> None:
    hub = AccessHubPage()
    buttons = hub.findChildren(QPushButton)
    labels = [button.text() for button in buttons]
    assert "Open" in labels


def test_access_view_stacks_manage_page(qapp) -> None:
    view = AccessView()
    assert view.manage_group_memberships_view is not None
    view.open_manage_group_memberships()
    stack = view.findChild(QStackedWidget)
    assert stack is not None
    assert stack.currentWidget() is view.manage_group_memberships_view


def test_exchange_disconnected_row_has_no_checkbox(qapp) -> None:
    view = ManageGroupMembershipsView()
    panel = view._add_panel
    panel.populate_rows((_exchange_row(False),), complete=True)
    item = panel._table.item(0, 0)
    assert item is not None
    assert item.text() == "—"
    assert not item.flags() & Qt.ItemFlag.ItemIsUserCheckable


def test_exchange_connected_row_can_be_selected(qapp) -> None:
    view = ManageGroupMembershipsView()
    panel = view._add_panel
    panel.populate_rows((_exchange_row(True),), complete=True)
    item = panel._table.item(0, 0)
    assert item is not None
    assert item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    item.setCheckState(Qt.CheckState.Checked)
    assert panel.selected_group_ids == ("ex-g1",)


def test_disconnect_prunes_exchange_selection_keeps_graph(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.set_graph_connected(True)
    view.set_exchange_executable(True)
    view._add_panel.populate_rows((_exchange_row(True), _graph_row()), complete=True)
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    view._add_panel._table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    view.set_exchange_executable(False)
    assert view._add_panel.selected_group_ids == ("gr-g1",)


def test_non_user_target_blocks_review(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.set_graph_connected(True)
    now = datetime(2026, 1, 1)
    device = TargetIdentity(
        TargetType.DEVICE,
        "dev-1",
        "LAPTOP",
        "LAPTOP",
        "Intune",
        Path("/r.csv"),
        now,
    )
    user = TargetIdentity(
        TargetType.USER,
        "uid",
        "User",
        "user@contoso.com",
        "Users",
        Path("/u.csv"),
        now,
        user_hints=UserIdentityHints("uid", "user@contoso.com", None, "User", True, "Member"),
    )
    view.set_targets((user, device))
    view._add_panel.populate_rows((_graph_row(),), complete=True)
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert view._review.isEnabled() is False


def test_selection_order_preserved_in_panel(qapp) -> None:
    view = ManageGroupMembershipsView()
    rows = (
        GroupSearchRow(
            group_id="b",
            display_name="B",
            status_label="Static",
            eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
            supported=True,
            executable_now=True,
            classification_label="Graph copyable",
        ),
        GroupSearchRow(
            group_id="a",
            display_name="A",
            status_label="Static",
            eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
            supported=True,
            executable_now=True,
            classification_label="Graph copyable",
        ),
    )
    panel = view._add_panel
    panel.populate_rows(rows, complete=True)
    panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    panel._table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert panel.selected_group_ids == ("b", "a")
