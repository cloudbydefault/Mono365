from datetime import datetime
from unittest.mock import MagicMock

import pytest

from mono365.actions.definitions import (
    ACTION_CREATE_TAP,
    ACTION_DISABLE_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
    build_default_registry,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.plan import ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTargetOrigin
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult


TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
NOW = datetime(2026, 9, 24, 12, 0)


def _session(*, capabilities: frozenset[GraphCapability], provider=AuthProvider.DEPLOYMENT):
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=capabilities,
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=provider,
    )


def _live_user(object_id: str = TARGET, enabled: bool = True) -> LiveUser:
    return LiveUser(
        id=object_id,
        display_name="Test User",
        user_principal_name="user@example.test",
        mail=None,
        account_enabled=enabled,
        user_type="Member",
    )


class FakeUsers:
    def __init__(self, users: dict[str, LiveUser]) -> None:
        self._users = users
        self.get_calls: list[str] = []

    def get(self, identifier: str) -> LiveUser:
        self.get_calls.append(identifier)
        return self._users[identifier]


class FakeMutation:
    def __init__(self) -> None:
        self.post_calls: list[tuple[str, GraphCapability]] = []
        self.patch_calls: list[tuple[str, dict[str, object], GraphCapability]] = []

    def post(self, path, *, capability, json_body=None):
        self.post_calls.append((path, capability))
        return GraphMutationResult(success=True, status=200, request_id="req-1", payload={})

    def patch(self, path, *, capability, json_body):
        self.patch_calls.append((path, dict(json_body), capability))
        return GraphMutationResult(success=True, status=204, request_id="req-2", payload=None)


def test_registry_has_unique_v05_actions() -> None:
    registry = build_default_registry()
    ids = {item.action_id for item in registry.all()}
    from mono365.actions.definitions import (
        ACTION_COPY_GROUP_MEMBERSHIPS,
        ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        ACTION_DELETE_USERS,
        ACTION_MANAGE_ACCESS_PACKAGES,
        ACTION_MANAGE_GROUP_MEMBERSHIPS,
        ACTION_OFFBOARD_USERS,
    )
    from mono365.actions.definitions import (
        ACTION_DELETE_INTUNE_DEVICES,
        ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
        ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
        ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    )

    assert ids == {
        ACTION_REVOKE_SESSIONS,
        ACTION_DISABLE_USERS,
        ACTION_RESET_PASSWORD,
        ACTION_CREATE_TAP,
        ACTION_OFFBOARD_USERS,
        ACTION_DELETE_USERS,
        ACTION_COPY_GROUP_MEMBERSHIPS,
        ACTION_MANAGE_GROUP_MEMBERSHIPS,
        ACTION_MANAGE_ACCESS_PACKAGES,
        ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        ACTION_DELETE_INTUNE_DEVICES,
        ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
        ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    }


def test_manage_access_packages_scope_missing_before_execution() -> None:
    from mono365.actions.access_package_management import (
        AccessPackageAssignItem,
        AccessPackageManagementScope,
        AccessPackageManagementTarget,
        AccessPackagePolicyKind,
        AccessPackageTargetAssignments,
        AccessPackageTargetPreview,
    )
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            }
        )
    )
    scope = AccessPackageManagementScope(
        tenant_id=TENANT,
        targets=(AccessPackageManagementTarget(TARGET, "User", "user@example.test"),),
        assign_items=(
            AccessPackageAssignItem(
                "pkg",
                "Package",
                "pol",
                "Direct",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
        ),
        remove_items=(),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(TARGET, ()),
        ),
        target_previews=(
            AccessPackageTargetPreview(TARGET, "User", 1, 0, 0, 0),
        ),
    )
    plan = engine.create_manage_access_packages_plan(
        session,
        scope,
        {TARGET.casefold(): _live_user()},
    )
    plan, _ = engine.run_preflight(
        plan,
        session,
        users=FakeUsers({TARGET: _live_user()}),
    )
    plan = engine.mark_confirmed(plan)
    mutation = GraphMutationClient(MagicMock())
    with pytest.raises(ValueError, match="scope is missing"):
        engine.execute(
            plan,
            session,
            mutation,
            FakeUsers({TARGET: _live_user()}),
            graph_client=MagicMock(),
            access_package_management_scope=None,
        )
    assert plan.status is not ActionStatus.EXECUTING


def test_powershell_session_blocked_for_plan() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS}),
        provider=AuthProvider.POWERSHELL_TEST,
    )
    with pytest.raises(ValueError, match="deployment"):
        engine.create_plan(ACTION_REVOKE_SESSIONS, session)


def test_self_disable_blocked_in_preflight() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset(
            {
                GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
                GraphCapability.USERS_READ,
            }
        )
    )
    plan = engine.create_plan(ACTION_DISABLE_USERS, session)
    from mono365.actions.targets import ActionTarget

    target = ActionTarget(
        target_type="user",
        object_id=OPERATOR,
        display_name="Admin",
        user_principal_name="admin@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=_live_user(OPERATOR),
    )
    from mono365.actions.plan import ActionPlanTarget

    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Disabled",
            ),
        )
    )
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=FakeUsers({OPERATOR: _live_user(OPERATOR)}),
    )
    assert not preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.BLOCKED_SELF_DISABLE


def test_already_disabled_becomes_no_change() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset(
            {
                GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
                GraphCapability.USERS_READ,
            }
        )
    )
    plan = engine.create_plan(ACTION_DISABLE_USERS, session)
    from mono365.actions.targets import ActionTarget
    from mono365.actions.plan import ActionPlanTarget

    target = ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=_live_user(TARGET, enabled=False),
    )
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                live_state="Resolved",
                current_state="Disabled",
                planned_change="Disabled",
            ),
        )
    )
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=FakeUsers({TARGET: _live_user(TARGET, enabled=False)}),
    )
    assert preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.NO_CHANGE


def test_disable_refresh_failure_blocks_target() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset(
            {
                GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
                GraphCapability.USERS_READ,
            }
        )
    )
    plan = engine.create_plan(ACTION_DISABLE_USERS, session)
    from mono365.actions.targets import ActionTarget
    from mono365.actions.plan import ActionPlanTarget

    target = ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=_live_user(),
    )
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Disabled",
            ),
        )
    )

    class BrokenUsers:
        def get(self, _identifier: str):
            from mono365.graph.errors import GraphNetworkError, GraphErrorDetails

            raise GraphNetworkError(GraphErrorDetails(None, "network", "unreachable"))

    plan, preflight = engine.run_preflight(plan, session, users=BrokenUsers())
    assert not preflight.ready_for_preview
    assert plan.targets[0].target.resolution_error is not None


def test_execution_cannot_run_twice() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS})
    )
    plan = engine.create_plan(ACTION_REVOKE_SESSIONS, session)
    from mono365.actions.targets import ActionTarget
    from mono365.actions.plan import ActionPlanTarget

    target = ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=_live_user(),
    )
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Sessions active",
                planned_change="Revoke sign-in sessions",
            ),
        )
    )
    plan = plan.with_status(ActionStatus.PREVIEW_READY).with_confirmed()
    mutation = FakeMutation()
    from mono365.graph.auth_operations import AuthOperationPollResult, AuthOperationStatus, GraphAuthOperations

    class _NoPoll:
        def poll_until_terminal(self, location: str) -> AuthOperationPollResult:
            return AuthOperationPollResult(AuthOperationStatus.SUCCEEDED)

    auth_ops = GraphAuthOperations(MagicMock())  # type: ignore[name-defined]
    auth_ops.poll_until_terminal = _NoPoll().poll_until_terminal  # type: ignore[method-assign]
    finished, _, _ = engine.execute(
        plan,
        session,
        mutation,
        FakeUsers({TARGET: _live_user()}),
        auth_ops=auth_ops,
    )
    with pytest.raises(ValueError, match="already finished"):
        engine.execute(
            finished,
            session,
            mutation,
            FakeUsers({TARGET: _live_user()}),
            auth_ops=auth_ops,
        )


def test_mixed_ineligible_bulk_blocks_preview() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS})
    )
    plan = engine.create_plan(ACTION_REVOKE_SESSIONS, session)
    from mono365.actions.targets import ActionTarget
    from mono365.actions.plan import ActionPlanTarget

    good = ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id=TARGET,
            display_name="Good",
            user_principal_name="good@example.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
            live_user=_live_user(TARGET),
        ),
        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
        live_state="Resolved",
        current_state="Sessions active",
        planned_change="Revoke sign-in sessions",
    )
    bad = ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id=None,
            display_name=None,
            user_principal_name="missing@example.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
            resolution_error="not found",
        ),
        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
        live_state="Unresolved",
        current_state="—",
        planned_change="—",
    )
    plan = plan.with_targets((good, bad))
    plan, preflight = engine.run_preflight(plan, session)
    assert not preflight.ready_for_preview
