"""Compare User Groups UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QHeaderView, QLabel, QSizePolicy

from mono365.actions.offboarding_groups import classify_group
from mono365.graph.models import LiveUser
from mono365.actions.group_membership_copy import GroupMembershipCopyDirection
from mono365.tools.group_compare import (
    GroupComparisonResult,
    GroupComparisonRow,
    GroupCopyEligibility,
    GroupPresence,
    UserGroupMembershipSet,
    compare_group_memberships,
    membership_set_from_live,
)
from mono365.ui.group_compare_state import CompareCompletedPayload, GroupCompareController
from mono365.ui.views.compare_user_groups import (
    COMPARE_TABLE_MIN_HEIGHT_PX,
    CompareUserGroupsView,
)
from mono365.ui.views.tools import ToolsHubPage, ToolsView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_compare_filter_has_sensible_minimum_width(qapp) -> None:
    view = CompareUserGroupsView()
    assert view._filter.minimumWidth() >= 140


def test_compare_select_column_width_and_delegate(qapp) -> None:
    from mono365.ui.compare_group_select_delegate import (
        SELECT_COLUMN_WIDTH_PX,
        CompareGroupSelectDelegate,
    )

    view = CompareUserGroupsView()
    assert view._table.columnWidth(0) == SELECT_COLUMN_WIDTH_PX
    assert SELECT_COLUMN_WIDTH_PX >= 70
    header = view._table.horizontalHeader()
    assert header.sectionResizeMode(0) is QHeaderView.ResizeMode.Fixed
    delegate = view._table.itemDelegateForColumn(0)
    assert isinstance(delegate, CompareGroupSelectDelegate)
    header_item = view._table.horizontalHeaderItem(0)
    assert header_item is not None
    assert "copy" in header_item.toolTip().lower()


def test_compare_user_pickers_side_by_side_at_minimum_width(qapp) -> None:
    view = CompareUserGroupsView()
    view.resize(1050, 700)
    view.show()
    qapp.processEvents()
    assert view._user1.isVisible()
    assert view._user2.isVisible()
    assert view._user2.geometry().x() > view._user1.geometry().x()
    assert view._user1.geometry().y() == view._user2.geometry().y()


def test_compare_table_expands_with_minimum_height(qapp) -> None:
    view = CompareUserGroupsView()
    assert view._table.minimumHeight() == COMPARE_TABLE_MIN_HEIGHT_PX
    assert view._table.sizePolicy().verticalPolicy() is QSizePolicy.Policy.Expanding
    assert view._table.sizePolicy().horizontalPolicy() is QSizePolicy.Policy.Expanding


def test_compare_select_checkbox_centered_rect(qapp) -> None:
    from PyQt6.QtCore import QRect

    from mono365.ui.compare_group_select_delegate import (
        SELECT_CHECKBOX_SIZE_PX,
        CompareGroupSelectDelegate,
    )

    cell = QRect(0, 0, 76, 32)
    box = CompareGroupSelectDelegate.checkbox_rect(cell)
    assert box.width() == SELECT_CHECKBOX_SIZE_PX
    assert box.height() == SELECT_CHECKBOX_SIZE_PX
    assert box.center().x() == cell.center().x()
    assert box.center().y() == cell.center().y()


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
    graph = MagicMock()
    session = MagicMock()
    session.tenant_id = "tenant"
    graph.session = session
    view.bind_services(graph, GroupCompareController(MagicMock(session=session)))
    view._user1.set_resolved(
        LiveUser(
            id="a",
            display_name="A",
            user_principal_name="a@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        input_token="a",
    )
    view._user2.set_resolved(
        LiveUser(
            id="b",
            display_name="B",
            user_principal_name="b@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        input_token="b",
    )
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


def test_picker_edit_clears_live_user(qapp) -> None:
    from mono365.ui.live_user_picker import LiveUserPicker

    picker = LiveUserPicker("User 1")
    live = LiveUser(
        id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="Adele Vance",
        user_principal_name="adele@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    picker.set_resolved(live, input_token="adel van")
    assert picker.live_user() is not None
    picker._input.setText("Alex Wilber")
    picker._on_text_edited("Alex Wilber")
    assert picker.live_user() is None


def test_compare_disabled_after_picker_edit(qapp) -> None:
    view = CompareUserGroupsView()
    graph = MagicMock()
    graph.session = object()
    view.bind_services(graph, GroupCompareController(MagicMock(session=object())))
    view.set_graph_connected(True)
    live = LiveUser(
        id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="Adele Vance",
        user_principal_name="adele@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    view._user1.set_resolved(live, input_token="adel van")
    view._user2.set_resolved(
        LiveUser(
            id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="Alex",
            user_principal_name="alex@contoso.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        input_token="alex",
    )
    view._update_compare_enabled()
    assert view._compare_button.isEnabled()
    view._user1._input.setText("other")
    view._user1._on_text_edited("other")
    view._update_compare_enabled()
    assert not view._compare_button.isEnabled()


def test_stale_compare_result_ignored_when_users_change(qapp) -> None:
    view = CompareUserGroupsView()
    graph = MagicMock()
    session = MagicMock()
    session.tenant_id = "11111111-1111-4111-8111-111111111111"
    graph.session = session
    view.bind_services(graph, GroupCompareController(MagicMock(session=session)))
    adele = LiveUser(
        id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="Adele",
        user_principal_name="adele@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    alex = LiveUser(
        id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        display_name="Alex",
        user_principal_name="alex@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    megan = LiveUser(
        id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        display_name="Megan",
        user_principal_name="megan@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    view._user1.set_resolved(adele, input_token="adele")
    view._user2.set_resolved(alex, input_token="alex")
    from mono365.tools.group_compare import compare_group_memberships, membership_set_from_live

    result = compare_group_memberships(
        membership_set_from_live(adele, (), membership_complete=True, metadata_complete=True),
        membership_set_from_live(alex, (), membership_complete=True, metadata_complete=True),
    )
    view._user2.set_resolved(megan, input_token="megan")
    payload = CompareCompletedPayload(
        result=result,
        graph_generation=1,
        tenant_id=session.tenant_id,
        user1_object_id=adele.id,
        user2_object_id=alex.id,
        compare_token=1,
    )
    view._compare_done(payload)
    assert view._result is None
    assert view._table.rowCount() == 0


def test_disconnect_clears_compare_state(qapp) -> None:
    view = CompareUserGroupsView()
    graph = MagicMock()
    graph.session = object()
    view.bind_services(graph, GroupCompareController(MagicMock(session=object())))
    live = LiveUser(
        id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="A",
        user_principal_name="a@c.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    view._user1.set_resolved(live, input_token="a")
    view.set_graph_connected(False)
    assert view._user1.live_user() is None
    assert view._result is None


def test_stale_compare_completion_ignored(qapp) -> None:
    view = CompareUserGroupsView()
    session = MagicMock()
    session.tenant_id = "t"
    graph = MagicMock(session=session)
    controller = GroupCompareController(MagicMock(session=session))
    view.bind_services(graph, controller)
    view._user1.set_resolved(
        LiveUser(
            id="a",
            display_name="A",
            user_principal_name="a@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        input_token="a",
    )
    view._user2.set_resolved(
        LiveUser(
            id="b",
            display_name="B",
            user_principal_name="b@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        input_token="b",
    )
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


def _copyable_compare_view(qapp):
    view = CompareUserGroupsView()
    group = classify_group(
        {
            "id": "11111111-1111-4111-8111-111111111101",
            "displayName": "Communications",
            "securityEnabled": False,
            "mailEnabled": True,
            "groupTypes": ["Unified"],
            "onPremisesSyncEnabled": False,
        }
    )
    u1 = membership_set_from_live(
        LiveUser(
            id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Allan",
            user_principal_name="allan@c.com",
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
            id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="Alex",
            user_principal_name="alex@c.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    result = compare_group_memberships(u1, u2)
    session = MagicMock()
    session.tenant_id = "tenant"
    graph = MagicMock(session=session)
    view.bind_services(graph, GroupCompareController(MagicMock(session=session)))
    view.set_session_copy_policy(
        allows_production=True,
        graph_copy_available=True,
        exchange_copy_available=False,
        graph_generation=1,
    )
    view.set_graph_connected(True)
    view._user1.set_resolved(_live_from_set(u1), input_token="allan")
    view._user2.set_resolved(_live_from_set(u2), input_token="alex")
    payload = CompareCompletedPayload(
        result=result,
        graph_generation=1,
        tenant_id="tenant",
        user1_object_id=u1.object_id,
        user2_object_id=u2.object_id,
        compare_token=1,
    )
    view._compare_done(payload)
    return view


def _live_from_set(membership_set):
    return LiveUser(
        id=membership_set.object_id,
        display_name=membership_set.display_name,
        user_principal_name=membership_set.user_principal_name,
        mail=None,
        account_enabled=membership_set.account_enabled,
        user_type="Member",
    )


def test_copy_buttons_disabled_without_selection(qapp) -> None:
    view = _copyable_compare_view(qapp)
    assert not view._copy_to_user2.isEnabled()
    assert not view._copy_to_user1.isEnabled()


def test_copy_to_user2_enabled_with_valid_selection(qapp) -> None:
    from PyQt6.QtCore import Qt

    view = _copyable_compare_view(qapp)
    item = view._table.item(0, 0)
    item.setCheckState(Qt.CheckState.Checked)
    view._on_table_item_changed(item)
    assert view._copy_to_user2.isEnabled()
    assert not view._copy_to_user1.isEnabled()


def test_copy_prepare_emits_without_mutation(qapp) -> None:
    from PyQt6.QtCore import Qt

    view = _copyable_compare_view(qapp)
    item = view._table.item(0, 0)
    item.setCheckState(Qt.CheckState.Checked)
    view._on_table_item_changed(item)
    captured = []
    view.copy_prepare_requested.connect(
        lambda direction, ids: captured.append((direction, ids))
    )
    view._copy_to_user2.click()
    assert captured
    assert captured[0][0] is GroupMembershipCopyDirection.USER1_TO_USER2


def test_permission_limited_disables_copy_keeps_compare(qapp) -> None:
    view = _copyable_compare_view(qapp)
    view.set_session_copy_policy(
        allows_production=True,
        graph_copy_available=False,
        exchange_copy_available=False,
        graph_generation=1,
    )
    from PyQt6.QtCore import Qt

    item = view._table.item(0, 0)
    item.setCheckState(Qt.CheckState.Checked)
    view._on_table_item_changed(item)
    assert not view._copy_to_user2.isEnabled()
    assert view._compare_button.isEnabled()


def test_user_change_clears_copy_selection(qapp) -> None:
    from PyQt6.QtCore import Qt

    view = _copyable_compare_view(qapp)
    item = view._table.item(0, 0)
    item.setCheckState(Qt.CheckState.Checked)
    view._on_table_item_changed(item)
    assert view._selected_group_ids
    view._user1._input.setText("changed")
    view._user1._on_text_edited("changed")
    view._on_user_selection_changed()
    assert not view._selected_group_ids
