"""Entra role comparison domain, discovery, and controller tests."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from mono365.actions.offboarding_advanced_inventory import (
    DirectoryRoleAssignmentInventory,
)
from mono365.graph.role_compare_read import CurrentEligibleRoleInstanceInventory
from mono365.graph.models import LiveUser
from mono365.tools.role_compare import (
    EntraRoleMembership,
    EntraRoleState,
    RolePresence,
    UserEntraRoleDiscovery,
    build_active_memberships,
    compare_entra_roles,
    discovery_from_live,
    discover_user_entra_roles,
    format_scope_label,
    membership_from_active,
    membership_from_current_eligible,
)
from mono365.ui.role_compare_state import EntraRoleCompareController


def _live(user_id: str, name: str = "User") -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


ROLE_A = "11111111-1111-4111-8111-111111111101"
ROLE_B = "22222222-2222-4222-8222-222222222222"


def _membership(
    role_id: str,
    *,
    name: str = "Admin",
    state: EntraRoleState = EntraRoleState.ACTIVE,
    directory_scope: str | None = "/",
    app_scope: str | None = None,
) -> EntraRoleMembership:
    return EntraRoleMembership(
        role_definition_id=role_id,
        display_name=name,
        state=state,
        directory_scope_id=directory_scope,
        app_scope_id=app_scope,
        assignment_id="assign-1" if state is EntraRoleState.ACTIVE else None,
        schedule_id="sched-1" if state is EntraRoleState.ELIGIBLE else None,
    )


def _user_discovery(
    live: LiveUser,
    *,
    active: tuple[EntraRoleMembership, ...] = (),
    eligible: tuple[EntraRoleMembership, ...] = (),
    active_complete: bool = True,
    eligible_complete: bool = True,
    active_error: str | None = None,
    eligible_error: str | None = None,
) -> UserEntraRoleDiscovery:
    return discovery_from_live(
        live,
        active_roles=active,
        eligible_roles=eligible,
        active_complete=active_complete,
        eligible_complete=eligible_complete,
        active_error=active_error,
        eligible_error=eligible_error,
    )


def test_common_active_tenant_scope() -> None:
    role = _membership(ROLE_A, name="Groups Administrator")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(role,)),
        _user_discovery(u2, active=(role,)),
    )
    assert len(result.rows) == 1
    assert result.common_count == 1
    assert result.rows[0].user1_present is RolePresence.MEMBER


def test_same_display_name_different_role_ids() -> None:
    r1 = _membership(ROLE_A, name="Admin")
    r2 = _membership(ROLE_B, name="Admin")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(r1,)),
        _user_discovery(u2, active=(r2,)),
    )
    assert len(result.rows) == 2
    assert result.common_count == 0


def test_active_vs_eligible_separate_rows() -> None:
    active = _membership(ROLE_A, name="Groups Administrator", state=EntraRoleState.ACTIVE)
    eligible = _membership(
        ROLE_A,
        name="Groups Administrator",
        state=EntraRoleState.ELIGIBLE,
    )
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(active,)),
        _user_discovery(u2, eligible=(eligible,)),
    )
    assert len(result.rows) == 2
    assert result.common_count == 0
    states = {row.state for row in result.rows}
    assert states == {EntraRoleState.ACTIVE, EntraRoleState.ELIGIBLE}


def test_different_directory_scope_separate_rows() -> None:
    r1 = _membership(ROLE_A, directory_scope="/")
    r2 = _membership(ROLE_A, directory_scope="/administrativeUnits/au-1")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(r1,)),
        _user_discovery(u2, active=(r2,)),
    )
    assert len(result.rows) == 2


def test_different_app_scope_separate_rows() -> None:
    r1 = _membership(ROLE_A, directory_scope=None, app_scope="app-1")
    r2 = _membership(ROLE_A, directory_scope=None, app_scope="app-2")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(r1,)),
        _user_discovery(u2, active=(r2,)),
    )
    assert len(result.rows) == 2


def test_user1_only_active() -> None:
    role = _membership(ROLE_A)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(role,)),
        _user_discovery(u2),
    )
    assert result.only_user1_count == 1
    assert result.rows[0].user2_present is RolePresence.MISSING


def test_user2_only_eligible() -> None:
    role = _membership(ROLE_A, state=EntraRoleState.ELIGIBLE)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1),
        _user_discovery(u2, eligible=(role,)),
    )
    assert result.only_user2_count == 1


def test_deterministic_sort() -> None:
    z = _membership(ROLE_B, name="Zeta Admin")
    a = _membership(ROLE_A, name="Alpha Admin")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(z, a)),
        _user_discovery(u2),
    )
    assert result.rows[0].display_name == "Alpha Admin"


def test_duplicate_assignments_collapse_by_key() -> None:
    role = _membership(ROLE_A)
    duplicate = _membership(ROLE_A, name="Other label")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(role, duplicate)),
        _user_discovery(u2),
    )
    assert len(result.rows) == 1


def test_active_lane_incomplete_excludes_active_rows() -> None:
    role = _membership(ROLE_A)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, active=(role,), active_complete=False, active_error="denied"),
        _user_discovery(u2, active=(role,)),
    )
    assert result.active_lane_complete is False
    assert result.active_row_count == 0
    assert result.status_messages


def test_eligible_unavailable_active_still_compares() -> None:
    role = _membership(ROLE_A)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(
            u1,
            active=(role,),
            eligible_complete=False,
            eligible_error="PIM unavailable",
        ),
        _user_discovery(u2, active=(role,), eligible_complete=False, eligible_error="PIM unavailable"),
    )
    assert result.active_lane_complete is True
    assert result.eligible_lane_complete is False
    assert result.common_count == 1
    assert result.eligible_row_count == 0


def test_discover_user_entra_roles_maps_inventory() -> None:
    live = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    client = MagicMock()
    active = DirectoryRoleAssignmentInventory(
        assignment_id="a1",
        role_definition_id=ROLE_A,
        display_name="Role A",
        directory_scope_id="/",
        app_scope_id=None,
    )
    eligible = CurrentEligibleRoleInstanceInventory(
        instance_id="inst-1",
        role_definition_id=ROLE_B,
        display_name="Role B",
        directory_scope_id="/",
        app_scope_id=None,
    )
    with patch(
        "mono365.tools.role_compare.discover_direct_directory_roles",
        return_value=((active,), True, None),
    ), patch(
        "mono365.tools.role_compare.discover_current_eligible_directory_roles",
        return_value=((eligible,), True, None),
    ):
        discovery = discover_user_entra_roles(client, live)
    assert len(discovery.active_roles) == 1
    assert discovery.active_roles[0].state is EntraRoleState.ACTIVE
    assert len(discovery.eligible_roles) == 1


def test_network_error_not_zero_roles() -> None:
    live = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    client = MagicMock()
    with patch(
        "mono365.tools.role_compare.discover_direct_directory_roles",
        return_value=((), False, "network down"),
    ), patch(
        "mono365.tools.role_compare.discover_current_eligible_directory_roles",
        return_value=((), True, None),
    ):
        discovery = discover_user_entra_roles(client, live)
    assert discovery.active_roles == ()
    assert discovery.active_error == "network down"
    assert discovery.active_complete is False


def test_active_missing_role_definition_incomplete_lane() -> None:
    item = DirectoryRoleAssignmentInventory(
        assignment_id="aid",
        role_definition_id="",
        display_name="Bad",
        directory_scope_id="/",
    )
    roles, complete, error = build_active_memberships((item,), pages_complete=True, graph_error=None)
    assert roles == ()
    assert complete is False
    assert error is not None
    assert "role definition" in error.lower()


def test_active_missing_role_definition_does_not_use_assignment_id() -> None:
    item = DirectoryRoleAssignmentInventory(
        assignment_id="unique-assignment",
        role_definition_id="",
        display_name="Bad",
        directory_scope_id="/",
    )
    with pytest.raises(ValueError):
        membership_from_active(item)


def test_eligible_lane_usable_when_active_incomplete() -> None:
    role = _membership(ROLE_A)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(
            u1,
            active=(role,),
            active_complete=False,
            active_error="missing role definition",
        ),
        _user_discovery(u2, eligible=(role,)),
    )
    assert result.active_lane_complete is False
    assert result.eligible_lane_complete is True
    assert result.eligible_row_count >= 0


def test_format_scope_tenant() -> None:
    label, tooltip = format_scope_label("/", None)
    assert label == "Tenant"
    assert "/" in tooltip


def test_common_current_eligible_same_scope() -> None:
    eligible = EntraRoleMembership(
        role_definition_id=ROLE_A,
        display_name="Admin",
        state=EntraRoleState.ELIGIBLE,
        directory_scope_id="/",
        app_scope_id=None,
    )
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    result = compare_entra_roles(
        _user_discovery(u1, eligible=(eligible,)),
        _user_discovery(u2, eligible=(eligible,)),
    )
    assert result.common_count == 1
    assert result.rows[0].state is EntraRoleState.ELIGIBLE


def test_current_eligible_instance_maps_to_eligible_state() -> None:
    item = CurrentEligibleRoleInstanceInventory(
        instance_id="inst-1",
        role_definition_id=ROLE_A,
        display_name="Eligible Admin",
        directory_scope_id="/",
    )
    membership = membership_from_current_eligible(item)
    assert membership.state is EntraRoleState.ELIGIBLE
    assert membership.role_definition_id == ROLE_A
    assert membership.instance_id == "inst-1"


class _HoldPool:
    def __init__(self) -> None:
        self.workers: list = []

    def start(self, worker) -> None:
        self.workers.append(worker)


def test_stale_compare_completion_ignored(qapp) -> None:
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    pool = _HoldPool()
    controller = EntraRoleCompareController(service, thread_pool=pool)
    completed: list = []
    controller.compare_completed.connect(completed.append)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Two")
    with patch(
        "mono365.ui.role_compare_state.discover_user_entra_roles",
        side_effect=lambda _client, live: _user_discovery(live),
    ):
        controller.start_compare(u1, u2)
        worker_a = pool.workers[0]
        controller.start_compare(u1, u2)
        worker_b = pool.workers[1]
        worker_b.run()
        qapp.processEvents()
        assert len(completed) == 1
        worker_a.run()
        qapp.processEvents()
    assert len(completed) == 1


def test_same_user_compare_rejected() -> None:
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    controller = EntraRoleCompareController(service)
    live = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "One")
    with pytest.raises(ValueError, match="different users"):
        controller.start_compare(live, live)
