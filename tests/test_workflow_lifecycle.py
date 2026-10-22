"""Workflow lifecycle helpers and access workflow isolation."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from mono365.actions.plan import ActionStatus
from mono365.graph.models import LiveUser
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionStatus,
    row_from_live_user,
)
from mono365.ui.group_management_state import GroupSearchCompletedPayload, GroupSearchPanel
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload
from mono365.ui.views.autopilot_cleanup import AutopilotCleanupView
from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView
from mono365.ui.autopilot_cleanup_state import AutopilotCleanupPayload
from mono365.ui.workflow_lifecycle import (
    WorkflowOperationScope,
    WorkflowPhase,
    can_release_action_plan,
    fresh_entry_allowed,
    plan_is_terminal,
    stale_async_response,
)
from mono365.ui.workflow_routing import workflow_origin_section
from mono365.actions.definitions import (
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_OFFBOARD_USERS,
)
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.ui.group_management_state import GroupSearchRow

TENANT = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_plan_is_terminal_includes_failed() -> None:
    assert plan_is_terminal(ActionStatus.SUCCEEDED)
    assert plan_is_terminal(ActionStatus.FAILED)
    assert not plan_is_terminal(ActionStatus.PREVIEW_READY)


def test_fresh_entry_blocked_when_busy_or_executing() -> None:
    assert not fresh_entry_allowed(action_busy=True, plan_status=None)
    assert not fresh_entry_allowed(
        action_busy=False,
        plan_status=ActionStatus.EXECUTING,
    )
    assert fresh_entry_allowed(action_busy=False, plan_status=ActionStatus.SUCCEEDED)


def test_stale_async_response() -> None:
    assert stale_async_response(operation_generation=2, response_generation=1)
    assert not stale_async_response(operation_generation=2, response_generation=2)


def test_workflow_scope_bump_invalidates_accept() -> None:
    scope = WorkflowOperationScope()
    assert scope.accept(0)
    scope.bump()
    assert not scope.accept(0)
    assert scope.accept(1)


def _live() -> LiveUser:
    return LiveUser(
        id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _resolve_one(view: ManageGroupMembershipsView) -> None:
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    batch = UpnResolutionBatch("b", TENANT, 1, (row,))
    view._user_selector._resolve_done(
        UpnResolveCompletedPayload(batch=batch, resolve_token=1)
    )


def test_begin_new_operation_clears_users_and_groups(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _resolve_one(view)
    view.show_memberships_page()
    view._add_panel.populate_rows(
        (
            GroupSearchRow(
                group_id="g1",
                display_name="Team",
                status_label="Static",
                eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                supported=True,
                executable_now=True,
                classification_label="Graph copyable",
            ),
        ),
        complete=True,
    )
    view._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert view._user_selector.selected_action_user_count() == 1
    assert view._add_panel.selected_group_ids

    view.begin_new_operation()

    assert view.workflow_page == 0
    assert view._user_selector.selected_action_user_count() == 0
    assert view._add_panel.selected_group_ids == ()
    assert view.workflow_phase is WorkflowPhase.IDLE
    assert not view._completed_banner.isVisible()


def test_stale_group_search_ignored_after_begin_new(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _resolve_one(view)
    view._search_operation_generation = view._workflow.generation
    view.begin_new_operation()
    payload = GroupSearchCompletedPayload(
        panel=GroupSearchPanel.ADD,
        rows=(),
        complete=True,
        query="team",
        graph_generation=1,
        tenant_id=TENANT,
        search_token=1,
    )
    view._search_completed(payload)
    assert view._add_panel._table.rowCount() == 0


def test_mark_completed_shows_banner(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.mark_workflow_editing()
    view.mark_workflow_completed()
    assert view.workflow_phase is WorkflowPhase.COMPLETED
    assert not view._completed_banner.isHidden()


def test_show_all_empty_query_stale_after_begin_new(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _resolve_one(view)
    view._search_operation_generation = view._workflow.generation
    view.begin_new_operation()
    payload = GroupSearchCompletedPayload(
        panel=GroupSearchPanel.ADD,
        rows=(
            GroupSearchRow(
                group_id="g1",
                display_name="Team",
                status_label="Static",
                eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                supported=True,
                executable_now=True,
                classification_label="Graph copyable",
            ),
        ),
        complete=True,
        query="",
        graph_generation=1,
        tenant_id=TENANT,
        search_token=1,
    )
    view._search_completed(payload)
    assert view._add_panel._table.rowCount() == 0


def test_autopilot_begin_new_clears_selection(qapp) -> None:
    view = AutopilotCleanupView()
    view._selected_order.append("ap-1")
    view.begin_new_operation()
    assert view._selected_order == []
    assert view._search.text() == ""


def test_stale_autopilot_inventory_ignored(qapp) -> None:
    view = AutopilotCleanupView()
    view._inventory_generation = view._workflow.generation
    view.begin_inventory_load()
    view.begin_new_operation()
    payload = AutopilotCleanupPayload(
        candidates=(),
        tenant_id=TENANT,
        graph_generation=1,
        inventory_token=1,
    )
    view._inventory_completed(payload)
    assert view._candidates == ()


def test_can_release_action_plan_blocks_executing() -> None:
    assert not can_release_action_plan(
        action_busy=False,
        plan_status=ActionStatus.EXECUTING,
    )
    assert can_release_action_plan(
        action_busy=False,
        plan_status=ActionStatus.PARTIAL,
    )


def test_workflow_origin_section_mapping() -> None:
    assert workflow_origin_section(ACTION_MANAGE_GROUP_MEMBERSHIPS) == "access"
    assert workflow_origin_section(ACTION_OFFBOARD_USERS) == "home"
    assert workflow_origin_section(ACTION_DELETE_INTUNE_DEVICES) == "devices"
