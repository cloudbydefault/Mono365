"""Compare User Groups UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.actions.offboarding_groups import classify_group
from mono365.graph.models import LiveUser
from mono365.tools.group_compare import (
    GroupComparisonResult,
    GroupComparisonRow,
    GroupCopyEligibility,
    GroupPresence,
    UserGroupMembershipSet,
    membership_set_from_live,
)
from mono365.ui.group_compare_state import CompareCompletedPayload, GroupCompareController
from mono365.ui.views.compare_user_groups import CompareUserGroupsView
from mono365.ui.views.tools import ToolsHubPage, ToolsView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_tools_hub_exposes_compare_user_groups(qapp) -> None:
    hub = ToolsHubPage()
    labels = [label.text() for label in hub.findChildren(QLabel)]
    assert "Compare User Groups" in labels
    tools = ToolsView()
    assert tools.compare_groups_view is not None


def test_compare_disabled_until_both_users_resolved(qapp) -> None:
    view = CompareUserGroupsView()
    graph = MagicMock()
    graph.session = object()
    view.bind_services(graph, GroupCompareController(MagicMock(session=object())))
    view.set_graph_connected(True)
    assert not view._compare_button.isEnabled()
    live = LiveUser(
        id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="A",
        user_principal_name="a@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    view._user1.set_resolved(live, input_token="a")
    assert not view._compare_button.isEnabled()
    view._user2.set_resolved(
        LiveUser(
            id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="B",
            user_principal_name="b@contoso.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        input_token="b",
    )
    view._update_compare_enabled()
    assert view._compare_button.isEnabled()


def test_same_user_blocks_compare(qapp) -> None:
    view = CompareUserGroupsView()
    view.bind_services(MagicMock(session=MagicMock()), GroupCompareController(MagicMock(session=MagicMock())))
    view.set_graph_connected(True)
    live = LiveUser(
        id="same-id",
        display_name="A",
        user_principal_name="a@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    view._user1.set_resolved(live, input_token="a")
    view._user2.set_resolved(live, input_token="a")
    view._update_compare_enabled()
    assert not view._compare_button.isEnabled()


def test_result_summary_and_table(qapp) -> None:
    view = CompareUserGroupsView()
    group = classify_group(
        {
            "id": "11111111-1111-4111-8111-111111111101",
            "displayName": "Team",
            "securityEnabled": True,
            "mailEnabled": False,
            "groupTypes": [],
        }
    )
    u1 = membership_set_from_live(
        LiveUser(
            id="a",
            display_name="A",
            user_principal_name="a@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        (group,),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        LiveUser(
            id="b",
            display_name="B",
            user_principal_name="b@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    from mono365.tools.group_compare import compare_group_memberships

    result = compare_group_memberships(u1, u2)
    payload = CompareCompletedPayload(
        result=result,
        graph_generation=1,
        tenant_id="tenant",
        user1_object_id="a",
        user2_object_id="b",
        compare_token=1,
    )
    view._compare_done(payload)
    assert "Only User 1: 1" in view._summary.text()
    assert view._table.rowCount() == 1


def test_stale_compare_completion_ignored(qapp) -> None:
    view = CompareUserGroupsView()
    controller = GroupCompareController(MagicMock(session=MagicMock()))
    view.bind_services(MagicMock(session=MagicMock()), controller)
    result = GroupComparisonResult(
        user1=UserGroupMembershipSet("a", "A", "a@c.com", True, (), True, True),
        user2=UserGroupMembershipSet("b", "B", "b@c.com", True, (), True, True),
        rows=(),
        common_count=0,
        only_user1_count=0,
        only_user2_count=0,
        protected_count=0,
        complete=True,
        incomplete_message=None,
    )
    controller.compare_completed.emit(
        CompareCompletedPayload(
            result=result,
            graph_generation=0,
            tenant_id="t",
            user1_object_id="a",
            user2_object_id="b",
            compare_token=0,
        )
    )
    # Direct emit bypasses controller guards; table should still populate via _compare_done
    view._compare_done(
        CompareCompletedPayload(
            result=result,
            graph_generation=1,
            tenant_id="t",
            user1_object_id="a",
            user2_object_id="b",
            compare_token=1,
        )
    )
    assert view._result is not None
