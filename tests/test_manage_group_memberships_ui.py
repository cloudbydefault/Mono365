"""Manage group memberships Access UI."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QStackedWidget

from mono365.graph.models import LiveUser
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    row_from_live_user,
)
from mono365.ui.group_management_state import GroupSearchRow
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload
from mono365.ui.views.access import AccessHubPage, AccessView
from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView

TENANT = "11111111-1111-4111-8111-111111111111"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _live(user_id: str = USER, name: str = "User") -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name.lower().replace(' ', '')}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _policy(view: ManageGroupMembershipsView, **kwargs) -> None:
    view.set_graph_policy(
        connected=kwargs.get("connected", True),
        users_read=kwargs.get("users_read", True),
        graph_generation=kwargs.get("graph_generation", 1),
        tenant_id=kwargs.get("tenant_id", TENANT),
    )


def _exact_batch(*rows: UpnResolutionRow) -> UpnResolutionBatch:
    return UpnResolutionBatch("b", TENANT, 1, tuple(rows))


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


def _graph_row(group_id: str = "gr-g1") -> GroupSearchRow:
    return GroupSearchRow(
        group_id=group_id,
        display_name="Team",
        status_label="Static",
        eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
        supported=True,
        executable_now=True,
        classification_label="Graph copyable",
    )


def _resolve_exact(view: ManageGroupMembershipsView, *rows: UpnResolutionRow) -> None:
    view._user_selector._resolve_done(
        UpnResolveCompletedPayload(batch=_exact_batch(*rows), resolve_token=1)
    )


def test_page_opens_with_user_input_visible(qapp) -> None:
    view = ManageGroupMembershipsView()
    qapp.processEvents()
    assert view._user_selector._input.isVisibleTo(view)
    assert "Adele Vance" in view._user_selector._input.placeholderText()


def test_access_hub_card_no_target_basket_wording(qapp) -> None:
    hub = AccessHubPage()
    labels = [label.text() for label in hub.findChildren(QLabel)]
    joined = " ".join(labels).lower()
    assert "target basket" not in joined


def test_access_view_stacks_manage_page(qapp) -> None:
    view = AccessView()
    view.open_manage_group_memberships()
    stack = view.findChild(QStackedWidget)
    assert stack.currentWidget() is view.manage_group_memberships_view


def test_groups_disabled_without_confirmed_users(qapp) -> None:
    view = ManageGroupMembershipsView()
    assert view._groups_step.isEnabled() is False
    assert not view._add_panel._search.isEnabled()


def test_groups_enabled_after_exact_resolve(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    assert view._groups_step.isEnabled() is True


def test_suggested_row_not_action_user(qapp) -> None:
    view = ManageGroupMembershipsView()
    selector = view._user_selector
    row = UpnResolutionRow(
        row_id="r1",
        original_input="adel va",
        lookup_text="adel va",
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=None,
    )
    selector._resolve_done(
        UpnResolveCompletedPayload(batch=_exact_batch(row), resolve_token=1)
    )
    assert selector.selected_action_user_count() == 0


def test_uncheck_confirmed_user_disables_review(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    view._add_panel.populate_rows((_graph_row(),), complete=True)
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    view._user_selector._selected_row_ids.clear()
    view._user_selector.selection_changed.emit()
    view._on_user_selection_changed()
    assert not view._review.isEnabled()


def test_review_enabled_with_user_and_group(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    view._add_panel.populate_rows((_graph_row(),), complete=True)
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert view._review.isEnabled()


def test_review_emits_local_targets_not_basket(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    received: list = []

    def capture(targets, add_ids, remove_ids):
        received.append((targets, add_ids, remove_ids))

    view.review_prepare_requested.connect(capture)
    view._add_panel._selected.add("g1")
    view._add_panel._selected_order.append("g1")
    view._request_review()
    assert len(received) == 1
    assert received[0][0][0].user_hints.object_id == USER


def test_clear_resets_users_and_groups(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    view._add_panel.populate_rows((_graph_row(),), complete=True)
    view._user_selector.clear_all()
    assert not view._user_selector.has_confirmed_selected_users()
    assert view._add_panel._table.rowCount() == 0
    assert view._groups_step.isEnabled() is False


def test_graph_generation_change_invalidates_users(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=2,
        tenant_id=TENANT,
    )
    assert view._user_selector._batch_stale
    assert not view._groups_step.isEnabled()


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
    _policy(view)
    view.set_exchange_executable(True)
    view._add_panel.populate_rows((_exchange_row(True), _graph_row()), complete=True)
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    view._add_panel._table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    view.set_exchange_executable(False)
    assert view._add_panel.selected_group_ids == ("gr-g1",)


def test_selection_order_preserved_in_panel(qapp) -> None:
    view = ManageGroupMembershipsView()
    rows = (
        _graph_row("b"),
        _graph_row("a"),
    )
    panel = view._add_panel
    panel.populate_rows(rows, complete=True)
    panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    panel._table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert panel.selected_group_ids == ("b", "a")


def test_user_selection_changed_signal_on_resolve(qapp) -> None:
    view = ManageGroupMembershipsView()
    fired = 0

    def bump() -> None:
        nonlocal fired
        fired += 1

    view.user_selection_changed.connect(bump)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    assert fired >= 1
