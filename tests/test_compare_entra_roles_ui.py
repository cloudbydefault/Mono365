"""Compare Entra Roles UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QSizePolicy

from mono365.graph.models import LiveUser
from mono365.tools.role_compare import (
    EntraRoleComparisonResult,
    EntraRoleComparisonRow,
    EntraRoleKey,
    EntraRoleState,
    RolePresence,
    UserEntraRoleDiscovery,
    discovery_from_live,
)
from mono365.ui.role_compare_state import EntraRoleCompareController, RoleCompareCompletedPayload
from mono365.ui.views.compare_entra_roles import (
    ROLE_COMPARE_TABLE_MIN_HEIGHT_PX,
    CompareEntraRolesView,
    role_presence_table_item,
)
from mono365.ui.views.tools import ToolsHubPage, ToolsView
from mono365.ui.theme import COLORS, mix_hex


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _live(user_id: str) -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _discovery(
    live: LiveUser,
    *,
    active_complete: bool = True,
    eligible_complete: bool = True,
) -> UserEntraRoleDiscovery:
    return discovery_from_live(
        live,
        active_roles=(),
        eligible_roles=(),
        active_complete=active_complete,
        eligible_complete=eligible_complete,
        active_error=None,
        eligible_error=None,
    )


def test_tools_hub_exposes_compare_entra_roles(qapp) -> None:
    hub = ToolsHubPage()
    labels = [label.text() for label in hub.findChildren(QLabel)]
    assert "Compare Entra Roles" in labels
    tools = ToolsView()
    assert tools.compare_entra_roles_view is not None


def test_back_from_compare_entra_roles(qapp) -> None:
    tools = ToolsView()
    tools.open_compare_entra_roles()
    assert tools._stack.currentWidget() is tools.compare_entra_roles_view
    tools.compare_entra_roles_view.back_requested.emit()
    assert tools._stack.currentWidget() is tools._hub


def test_compare_disabled_until_two_users(qapp) -> None:
    view = CompareEntraRolesView()
    graph = MagicMock()
    graph.session = object()
    view.bind_services(graph, EntraRoleCompareController(graph))
    view.set_graph_policy(
        connected=True,
        active_read=True,
        eligible_read=True,
        graph_generation=1,
    )
    assert not view._compare_button.isEnabled()
    view._user1.set_resolved(
        _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        input_token="user1",
    )
    assert not view._compare_button.isEnabled()
    view._user2.set_resolved(
        _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        input_token="user2",
    )
    view._update_compare_enabled()
    assert view._compare_button.isEnabled()


def test_same_user_disables_compare(qapp) -> None:
    view = CompareEntraRolesView()
    graph = MagicMock()
    graph.session = object()
    view.bind_services(graph, EntraRoleCompareController(graph))
    view.set_graph_policy(
        connected=True,
        active_read=True,
        eligible_read=True,
        graph_generation=1,
    )
    live = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    view._user1.set_resolved(live, input_token="same")
    view._user2.set_resolved(live, input_token="same")
    assert not view._compare_button.isEnabled()


def test_table_dominates(qapp) -> None:
    view = CompareEntraRolesView()
    assert view._table.minimumHeight() == ROLE_COMPARE_TABLE_MIN_HEIGHT_PX
    assert view._table.sizePolicy().verticalPolicy() is QSizePolicy.Policy.Expanding


def test_filters_exist(qapp) -> None:
    view = CompareEntraRolesView()
    assert view._difference_filter.count() == 3
    assert view._state_filter.count() == 3


def _sample_result() -> EntraRoleComparisonResult:
    u1 = _discovery(_live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"))
    u2 = _discovery(_live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"))
    role_id = "11111111-1111-4111-8111-111111111101"
    key_active = EntraRoleKey(role_id, EntraRoleState.ACTIVE, "/", "")
    key_eligible = EntraRoleKey(role_id, EntraRoleState.ELIGIBLE, "/", "")
    rows = (
        EntraRoleComparisonRow(
            key=key_active,
            display_name="Admin",
            state=EntraRoleState.ACTIVE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MISSING,
        ),
        EntraRoleComparisonRow(
            key=key_eligible,
            display_name="Admin",
            state=EntraRoleState.ELIGIBLE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MISSING,
            user2_present=RolePresence.MEMBER,
        ),
    )
    return EntraRoleComparisonResult(
        user1=u1,
        user2=u2,
        rows=rows,
        common_count=0,
        only_user1_count=1,
        only_user2_count=1,
        active_row_count=1,
        eligible_row_count=1,
        active_lane_complete=True,
        eligible_lane_complete=True,
        status_messages=(),
    )


def test_renders_active_and_eligible_rows(qapp) -> None:
    view = CompareEntraRolesView()
    view._result = _sample_result()
    view._apply_filters()
    assert view._table.rowCount() == 2
    assert view._table.item(0, 1).text() == "Active"
    assert view._table.item(1, 1).text() == "Eligible"


def test_difference_filter(qapp) -> None:
    view = CompareEntraRolesView()
    view._result = _sample_result()
    view._difference_filter.setCurrentText("Common")
    view._apply_filters()
    assert view._table.rowCount() == 0
    view._difference_filter.setCurrentText("Differences")
    view._apply_filters()
    assert view._table.rowCount() == 2


def test_incomplete_discovery_shows_status(qapp) -> None:
    view = CompareEntraRolesView()
    graph = MagicMock()
    graph.session = MagicMock(tenant_id="tenant")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    view._user1.set_resolved(u1, input_token="u1")
    view._user2.set_resolved(u2, input_token="u2")
    result = EntraRoleComparisonResult(
        user1=_discovery(u1),
        user2=_discovery(u2),
        rows=(),
        common_count=0,
        only_user1_count=0,
        only_user2_count=0,
        active_row_count=0,
        eligible_row_count=0,
        active_lane_complete=False,
        eligible_lane_complete=False,
        status_messages=("Active-role comparison incomplete: denied",),
    )
    payload = RoleCompareCompletedPayload(
        result=result,
        graph_generation=1,
        tenant_id="tenant",
        user1_object_id=u1.id,
        user2_object_id=u2.id,
        compare_token=1,
    )
    view.bind_services(graph, EntraRoleCompareController(graph))
    view._compare_done(payload)
    assert "incomplete" in view._status.text().lower()


def test_disconnect_clears_result(qapp) -> None:
    view = CompareEntraRolesView()
    view._result = _sample_result()
    view.clear_live_state()
    assert view._result is None
    assert view._table.rowCount() == 0


def test_active_present_uses_teal_styling(qapp) -> None:
    from PyQt6.QtGui import QColor

    item = role_presence_table_item(
        RolePresence.MEMBER,
        EntraRoleState.ACTIVE,
        lane_confirmed=True,
    )
    assert item.text() == "✓ Active"
    assert item.foreground().color().name() == QColor(COLORS["teal"]).name()


def test_eligible_present_uses_teal_styling(qapp) -> None:
    from PyQt6.QtGui import QColor

    item = role_presence_table_item(
        RolePresence.MEMBER,
        EntraRoleState.ELIGIBLE,
        lane_confirmed=True,
    )
    assert item.text() == "✓ Eligible"
    assert "Eligible" in item.text()
    assert item.foreground().color().name() == QColor(COLORS["teal"]).name()


def test_missing_uses_danger_when_lane_confirmed(qapp) -> None:
    from PyQt6.QtGui import QColor

    item = role_presence_table_item(
        RolePresence.MISSING,
        EntraRoleState.ACTIVE,
        lane_confirmed=True,
    )
    assert item.text() == "− Missing"
    assert item.foreground().color().name() == QColor(COLORS["danger"]).name()
    expected_bg = mix_hex(COLORS["danger"], COLORS["background"], 0.14)
    assert item.background().color().name() == QColor(expected_bg).name()


def test_missing_stays_muted_when_lane_incomplete(qapp) -> None:
    from PyQt6.QtGui import QColor

    item = role_presence_table_item(
        RolePresence.MISSING,
        EntraRoleState.ELIGIBLE,
        lane_confirmed=False,
    )
    assert item.text() == "Missing"
    assert "−" not in item.text()
    assert item.foreground().color().name() == QColor(COLORS["muted"]).name()


def test_common_active_and_eligible_rows(qapp) -> None:
    from PyQt6.QtGui import QColor

    view = _view_with_result(_result_with_common_rows())
    view._difference_filter.setCurrentText("Common")
    view._apply_filters()
    assert view._table.rowCount() == 2
    for row in range(2):
        for column in (3, 4):
            cell = view._table.item(row, column)
            assert cell is not None
            assert cell.text().startswith("✓")
            assert cell.foreground().color().name() == QColor(COLORS["teal"]).name()
    view.close()


def test_same_role_different_states_remain_distinct(qapp) -> None:
    view = _view_with_result(_sample_result())
    names = [view._table.item(row, 0).text() for row in range(view._table.rowCount())]
    states = [view._table.item(row, 1).text() for row in range(view._table.rowCount())]
    assert names.count("Admin") == 2
    assert set(states) == {"Active", "Eligible"}
    view.close()


def test_incomplete_active_lane_mutes_missing_cells(qapp) -> None:
    from PyQt6.QtGui import QColor

    role_id = "11111111-1111-4111-8111-111111111101"
    key = EntraRoleKey(role_id, EntraRoleState.ACTIVE, "/", "")
    row = EntraRoleComparisonRow(
        key=key,
        display_name="User Administrator",
        state=EntraRoleState.ACTIVE,
        scope_label="Tenant",
        scope_tooltip="directoryScopeId: /",
        user1_present=RolePresence.MEMBER,
        user2_present=RolePresence.MISSING,
    )
    u1 = _discovery(_live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"))
    u2 = _discovery(_live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"))
    result = EntraRoleComparisonResult(
        user1=u1,
        user2=u2,
        rows=(row,),
        common_count=0,
        only_user1_count=1,
        only_user2_count=0,
        active_row_count=1,
        eligible_row_count=0,
        active_lane_complete=False,
        eligible_lane_complete=True,
        status_messages=("Active-role comparison incomplete: denied",),
    )
    view = _view_with_result(result)
    missing = view._table.item(0, 4)
    assert missing is not None
    assert missing.text() == "Missing"
    assert missing.foreground().color().name() == QColor(COLORS["muted"]).name()
    view.close()


def test_complete_compare_defaults_to_differences_filter(qapp) -> None:
    view = _view_with_result(_sample_result())
    assert view._difference_filter.currentText() == "Differences"
    assert view._table.rowCount() == 2
    view.close()


def test_incomplete_compare_keeps_all_filter(qapp) -> None:
    view = CompareEntraRolesView()
    graph = MagicMock()
    graph.session = MagicMock(tenant_id="tenant")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    view._user1.set_resolved(u1, input_token="u1")
    view._user2.set_resolved(u2, input_token="u2")
    result = EntraRoleComparisonResult(
        user1=_discovery(u1),
        user2=_discovery(u2),
        rows=(),
        common_count=0,
        only_user1_count=0,
        only_user2_count=0,
        active_row_count=0,
        eligible_row_count=0,
        active_lane_complete=False,
        eligible_lane_complete=True,
        status_messages=("Active-role comparison incomplete: denied",),
    )
    view.bind_services(graph, EntraRoleCompareController(graph))
    view._compare_done(
        RoleCompareCompletedPayload(
            result=result,
            graph_generation=1,
            tenant_id="tenant",
            user1_object_id=u1.id,
            user2_object_id=u2.id,
            compare_token=1,
        )
    )
    assert view._difference_filter.currentText() == "All"
    view.close()


def test_incomplete_compare_after_success_resets_difference_filter_to_all(
    qapp,
) -> None:
    view = _view_with_result(_sample_result())
    assert view._difference_filter.currentText() == "Differences"
    assert view._state_filter.currentText() == "Active + Eligible"
    role_id = "55555555-5555-4555-8555-555555555555"
    eligible_row = EntraRoleComparisonRow(
        key=EntraRoleKey(role_id, EntraRoleState.ELIGIBLE, "/", ""),
        display_name="Security Reader",
        state=EntraRoleState.ELIGIBLE,
        scope_label="Tenant",
        scope_tooltip="directoryScopeId: /",
        user1_present=RolePresence.MISSING,
        user2_present=RolePresence.MEMBER,
    )
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    incomplete = EntraRoleComparisonResult(
        user1=_discovery(u1, active_complete=False),
        user2=_discovery(u2),
        rows=(eligible_row,),
        common_count=0,
        only_user1_count=0,
        only_user2_count=1,
        active_row_count=0,
        eligible_row_count=1,
        active_lane_complete=False,
        eligible_lane_complete=True,
        status_messages=("Active-role comparison incomplete: denied",),
    )
    view._compare_done(
        RoleCompareCompletedPayload(
            result=incomplete,
            graph_generation=1,
            tenant_id="tenant",
            user1_object_id=u1.id,
            user2_object_id=u2.id,
            compare_token=2,
        )
    )
    assert view._difference_filter.currentText() == "All"
    assert view._state_filter.currentText() == "Active + Eligible"
    assert view._table.rowCount() == 1
    view.close()


def test_state_and_difference_filters_combine(qapp) -> None:
    view = _view_with_result(_sample_result())
    view._difference_filter.setCurrentText("Differences")
    view._state_filter.setCurrentText("Active")
    view._apply_filters()
    assert view._table.rowCount() == 1
    assert view._table.item(0, 1).text() == "Active"
    view.close()


def test_compare_roles_readable_at_operator_sizes(qapp) -> None:
    view = _view_with_result(_result_with_common_rows())
    for width, height in ((1050, 700), (1440, 900)):
        view.resize(width, height)
        view.show()
        qapp.processEvents()
        assert view._table.isVisible()
        assert view._legend.isVisible()
        assert view._table.columnWidth(0) > 80
    view.close()


def _view_with_result(result: EntraRoleComparisonResult) -> CompareEntraRolesView:
    view = CompareEntraRolesView()
    graph = MagicMock()
    graph.session = MagicMock(tenant_id="tenant")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    view._user1.set_resolved(u1, input_token="u1")
    view._user2.set_resolved(u2, input_token="u2")
    view.bind_services(graph, EntraRoleCompareController(graph))
    view._compare_done(
        RoleCompareCompletedPayload(
            result=result,
            graph_generation=1,
            tenant_id="tenant",
            user1_object_id=u1.id,
            user2_object_id=u2.id,
            compare_token=1,
        )
    )
    return view


def _result_with_common_rows() -> EntraRoleComparisonResult:
    u1 = _discovery(_live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"))
    u2 = _discovery(_live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"))
    role_id = "11111111-1111-4111-8111-111111111101"
    rows = (
        EntraRoleComparisonRow(
            key=EntraRoleKey(role_id, EntraRoleState.ACTIVE, "/", ""),
            display_name="Global Reader",
            state=EntraRoleState.ACTIVE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MEMBER,
        ),
        EntraRoleComparisonRow(
            key=EntraRoleKey(role_id, EntraRoleState.ELIGIBLE, "/", ""),
            display_name="Global Reader",
            state=EntraRoleState.ELIGIBLE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MEMBER,
        ),
        EntraRoleComparisonRow(
            key=EntraRoleKey(
                "22222222-2222-4222-8222-222222222222",
                EntraRoleState.ACTIVE,
                "/",
                "",
            ),
            display_name="Helpdesk Operator",
            state=EntraRoleState.ACTIVE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MISSING,
        ),
    )
    return EntraRoleComparisonResult(
        user1=u1,
        user2=u2,
        rows=rows,
        common_count=2,
        only_user1_count=1,
        only_user2_count=0,
        active_row_count=2,
        eligible_row_count=1,
        active_lane_complete=True,
        eligible_lane_complete=True,
        status_messages=(),
    )
