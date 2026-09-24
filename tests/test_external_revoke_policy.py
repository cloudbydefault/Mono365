from datetime import datetime

from mono365.actions.definitions import ACTION_REVOKE_SESSIONS, build_default_registry
from mono365.actions.engine import ActionEngine
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_policy import revoke_sessions_block_reason
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity

TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 24, 12, 0)


def _session() -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS}),
        connected_at=NOW,
        operator=OperatorIdentity("op", "Admin", "admin@example.test", None),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def test_internal_member_not_blocked() -> None:
    user = LiveUser("id", "User", "user@example.test", None, True, "Member", None)
    assert revoke_sessions_block_reason(user) is None


def test_external_invited_user_blocked() -> None:
    user = LiveUser(
        "id",
        "Guest",
        "guest_contoso.com#EXT#@tenant.onmicrosoft.com",
        None,
        True,
        "Guest",
        "PendingAcceptance",
    )
    assert revoke_sessions_block_reason(user) is not None


def test_bulk_plan_blocked_when_external_present() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session()
    plan = engine.create_plan(ACTION_REVOKE_SESSIONS, session)
    internal = ActionTarget(
        target_type="user",
        object_id="internal",
        display_name="Internal",
        user_principal_name="internal@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser("internal", "Internal", "internal@example.test", None, True, "Member"),
    )
    external = ActionTarget(
        target_type="user",
        object_id="external",
        display_name="External",
        user_principal_name="guest#EXT#@tenant.onmicrosoft.com",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            "external",
            "External",
            "guest#EXT#@tenant.onmicrosoft.com",
            None,
            True,
            "Guest",
            "Accepted",
        ),
    )
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=internal,
                eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                live_state="Resolved",
                current_state="Sessions active",
                planned_change="Revoke",
            ),
            ActionPlanTarget(
                target=external,
                eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                live_state="Resolved",
                current_state="Sessions active",
                planned_change="Revoke",
            ),
        )
    )
    plan, preflight = engine.run_preflight(plan, session)
    assert not preflight.ready_for_preview
    assert any(
        item.eligibility is TargetEligibility.BLOCKED_EXTERNAL for item in plan.targets
    )
