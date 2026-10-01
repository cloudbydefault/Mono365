"""Live group search on Manage Group Memberships."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.tools.group_compare import GroupCopyEligibility
from mono365.tools.upn_resolver import UpnResolutionStatus, row_from_live_user
from mono365.ui.group_management_state import (
    GroupSearchCompletedPayload,
    GroupSearchPanel,
    GroupSearchRow,
)
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload
from mono365.ui.views.manage_group_memberships import (
    LIVE_GROUP_SEARCH_DEBOUNCE_MS,
    ManageGroupMembershipsView,
    _EMPTY_SEARCH_STATUS,
)

TENANT = "11111111-1111-4111-8111-111111111111"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _graph_row(group_id: str = "gr-g1", name: str = "Team") -> GroupSearchRow:
    return GroupSearchRow(
        group_id=group_id,
        display_name=name,
        status_label="Static",
        eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
        supported=True,
        executable_now=True,
        classification_label="Graph copyable",
    )


@pytest.fixture
def bound_view(qapp) -> tuple[ManageGroupMembershipsView, MagicMock]:
    view = ManageGroupMembershipsView()
    controller = MagicMock()
    view.bind_services(MagicMock(), controller, user_resolver=MagicMock())
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    from mono365.graph.models import LiveUser

    live = LiveUser(
        id=USER,
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    row = row_from_live_user("r1", "User", live, status=UpnResolutionStatus.EXACT)
    from mono365.tools.upn_resolver import UpnResolutionBatch

    view._user_selector._resolve_done(
        UpnResolveCompletedPayload(
            batch=UpnResolutionBatch("b", TENANT, 1, (row,)),
            resolve_token=1,
        )
    )
    return view, controller


def test_search_button_removed(qapp) -> None:
    view = ManageGroupMembershipsView()
    buttons = [b.text() for b in view._add_panel.findChildren(QPushButton)]
    assert "Search" not in buttons
    assert "Show all" in buttons


def test_debounce_interval_default(qapp) -> None:
    view = ManageGroupMembershipsView()
    assert view._add_panel._debounce_ms == LIVE_GROUP_SEARCH_DEBOUNCE_MS


def test_typing_starts_debounce(qapp) -> None:
    view = ManageGroupMembershipsView()
    panel = view._add_panel
    panel._query.setText("s")
    panel._on_query_edited("s")
    assert panel._debounce.isActive()


def test_rapid_edits_restart_debounce(qapp) -> None:
    view = ManageGroupMembershipsView()
    panel = view._add_panel
    panel._query.setText("s")
    panel._on_query_edited("s")
    panel._query.setText("sg")
    panel._on_query_edited("sg")
    assert panel._debounce.isActive()
    emitted: list[str] = []
    panel.live_search_requested.connect(emitted.append)
    panel._query.setText("sg-f")
    panel.flush_pending_live_search()
    assert emitted == ["sg-f"]


def test_flush_emits_final_query(bound_view) -> None:
    view, controller = bound_view
    panel = view._add_panel
    panel._query.setText("retail")
    panel.flush_pending_live_search()
    controller.search.assert_called_once_with(GroupSearchPanel.ADD, "retail")


def test_add_and_remove_timers_independent(qapp) -> None:
    view = ManageGroupMembershipsView()
    view._add_panel._query.setText("a")
    view._add_panel._on_query_edited("a")
    view._remove_panel._query.setText("b")
    view._remove_panel._on_query_edited("b")
    assert view._add_panel._debounce.isActive()
    assert view._remove_panel._debounce.isActive()
    add_emitted: list[str] = []
    view._add_panel.live_search_requested.connect(add_emitted.append)
    view._add_panel.flush_pending_live_search()
    assert add_emitted == ["a"]
    assert view._remove_panel._debounce.isActive()


def test_empty_query_clears_visible_results(bound_view) -> None:
    view, _controller = bound_view
    panel = view._add_panel
    panel.populate_rows((_graph_row(),), complete=True)
    panel._query.setText("x")
    panel._on_query_edited("x")
    panel._query.clear()
    panel._on_query_edited("")
    assert panel._table.rowCount() == 0
    assert panel._status.text() == _EMPTY_SEARCH_STATUS


def test_empty_query_invalidates_only_that_panel(bound_view) -> None:
    view, controller = bound_view
    controller.reset_mock()
    view._add_panel._query.setText("x")
    view._add_panel._on_query_edited("x")
    view._add_panel._query.clear()
    view._add_panel._on_query_edited("")
    controller.invalidate_panel.assert_called_once_with(GroupSearchPanel.ADD)


def test_stale_query_payload_ignored(bound_view) -> None:
    view, _controller = bound_view
    panel = view._add_panel
    panel._query.setText("sg")
    payload = GroupSearchCompletedPayload(
        panel=GroupSearchPanel.ADD,
        rows=(_graph_row(name="Old"),),
        complete=True,
        query="s",
        graph_generation=1,
        tenant_id=TENANT,
        search_token=1,
    )
    view._search_completed(payload)
    assert panel._table.rowCount() == 0


def test_hidden_selection_preserved(bound_view) -> None:
    view, _controller = bound_view
    panel = view._add_panel
    panel.populate_rows((_graph_row("retail", "sg-Retail"),), complete=True)
    panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    panel.populate_rows((_graph_row("fin", "sg-Finance"),), complete=True)
    assert panel.selected_group_ids == ("retail",)


def test_returning_search_shows_checked(bound_view) -> None:
    view, _controller = bound_view
    panel = view._add_panel
    panel.populate_rows((_graph_row("retail", "sg-Retail"),), complete=True)
    panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    panel.populate_rows((_graph_row("fin", "sg-Finance"),), complete=True)
    panel.populate_rows((_graph_row("retail", "sg-Retail"),), complete=True)
    assert panel._table.item(0, 0).checkState() is Qt.CheckState.Checked


def test_show_all_stops_debounce_and_clears_query(bound_view) -> None:
    view, controller = bound_view
    panel = view._add_panel
    panel._query.setText("s")
    panel._on_query_edited("s")
    panel.show_all_button.click()
    assert not panel._debounce.isActive()
    assert panel._query.text() == ""
    controller.invalidate_panel.assert_called_with(GroupSearchPanel.ADD)
    controller.show_all.assert_called_once_with(GroupSearchPanel.ADD)


def test_typing_after_show_all_resumes_live_search(bound_view) -> None:
    view, controller = bound_view
    panel = view._add_panel
    panel.show_all_button.click()
    controller.reset_mock()
    panel._query.setText("f")
    panel.flush_pending_live_search()
    controller.search.assert_called_once_with(GroupSearchPanel.ADD, "f")


def test_page_hidden_stops_timers(bound_view) -> None:
    view, _controller = bound_view
    view._add_panel._query.setText("a")
    view._add_panel._on_query_edited("a")
    view._remove_panel._query.setText("b")
    view._remove_panel._on_query_edited("b")
    view.on_page_hidden()
    assert not view._add_panel._debounce.isActive()
    assert not view._remove_panel._debounce.isActive()


def test_graph_disconnect_stops_timers(bound_view) -> None:
    view, controller = bound_view
    view._add_panel._query.setText("a")
    view._add_panel._on_query_edited("a")
    view.set_graph_policy(
        connected=False,
        users_read=False,
        graph_generation=1,
        tenant_id=None,
    )
    assert not view._add_panel._debounce.isActive()
    controller.invalidate_pending.assert_called()


def test_mutual_exclusion_with_live_results(bound_view) -> None:
    view, _controller = bound_view
    view._add_panel.populate_rows((_graph_row("g1", "Retail"),), complete=True)
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    view._sync_mutual_exclusion()
    view._remove_panel.populate_rows((_graph_row("g1", "Retail"),), complete=True)
    view._sync_mutual_exclusion()
    item = view._remove_panel._table.item(0, 0)
    assert item is not None
    assert not item.flags() & Qt.ItemFlag.ItemIsUserCheckable


def test_exchange_disconnected_non_selectable(qapp) -> None:
    view = ManageGroupMembershipsView()
    row = GroupSearchRow(
        group_id="ex-g1",
        display_name="DL",
        status_label="Distribution",
        eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
        supported=True,
        executable_now=False,
        classification_label="Exchange-managed · Connect Exchange Online",
    )
    view._add_panel.populate_rows((row,), complete=True)
    item = view._add_panel._table.item(0, 0)
    assert item.text() == "—"


def test_zero_results_message(qapp) -> None:
    view = ManageGroupMembershipsView()
    view._add_panel.populate_rows((), complete=True)
    assert view._add_panel._status.text() == "No groups found."


def test_searching_status(qapp) -> None:
    view = ManageGroupMembershipsView()
    view._add_panel.set_searching_status("sg-fin")
    assert 'Searching for "sg-fin"' in view._add_panel._status.text()
