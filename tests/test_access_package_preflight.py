"""Action Center preflight for manage access packages."""

from datetime import datetime

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
    AccessPackagePolicyKind,
    AccessPackageTargetAssignments,
    AccessPackageTargetPreview,
)
from mono365.actions.definitions import build_default_registry
from mono365.actions.engine import ActionEngine
from mono365.actions.plan import TargetEligibility
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity

TENANT = "11111111-1111-4111-8111-111111111111"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 9, 24, 12, 0)
WRITE_CAPS = frozenset(
    {
        GraphCapability.USERS_READ,
        GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
    }
)


def _session(*, capabilities: frozenset[GraphCapability]) -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=capabilities,
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _live() -> LiveUser:
    return LiveUser(
        id=TARGET,
        display_name="Alex Wilber",
        user_principal_name="alex@example.test",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _scope(
    preview: AccessPackageTargetPreview,
    *,
    assign_items: tuple[AccessPackageAssignItem, ...] | None = None,
) -> AccessPackageManagementScope:
    if assign_items is None:
        assign_items = (
            AccessPackageAssignItem(
                "pkg-1",
                "PA_RM_FLOA",
                "pol-1",
                "Initial Policy",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
        )
    return AccessPackageManagementScope(
        tenant_id=TENANT,
        targets=(AccessPackageManagementTarget(TARGET, "Alex Wilber", "alex@example.test"),),
        assign_items=assign_items,
        remove_items=(),
        remove_assignments_by_target=(AccessPackageTargetAssignments(TARGET, ()),),
        target_previews=(preview,),
    )


def _preflight(scope: AccessPackageManagementScope, *, capabilities=WRITE_CAPS):
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(capabilities=capabilities)
    plan = engine.create_manage_access_packages_plan(
        session,
        scope,
        {TARGET.casefold(): _live()},
    )
    plan, _preflight = engine.run_preflight(plan, session)
    return plan.targets[0]


def test_preflight_preserves_access_package_current_state() -> None:
    preview = AccessPackageTargetPreview(TARGET, "Alex Wilber", 1, 0, 0, 0)
    item = _preflight(_scope(preview))
    assert item.current_state == "Assign: 1 missing · 0 already assigned"
    assert "Sessions active" not in item.current_state


def test_preflight_preserves_access_package_planned_change() -> None:
    preview = AccessPackageTargetPreview(TARGET, "Alex Wilber", 1, 0, 0, 0)
    item = _preflight(_scope(preview))
    assert item.planned_change == "Assign 1 packages · Remove 0 packages"


def test_preflight_no_change_eligibility_survives() -> None:
    preview = AccessPackageTargetPreview(TARGET, "Alex Wilber", 0, 1, 0, 0)
    item = _preflight(_scope(preview))
    assert item.eligibility is TargetEligibility.NO_CHANGE
    assert "Assign:" in (item.current_state or "")
    assert item.planned_change == "Assign 1 packages · Remove 0 packages"


def test_preflight_blocked_permission_retains_scoped_intent() -> None:
    preview = AccessPackageTargetPreview(TARGET, "Alex Wilber", 1, 0, 0, 0)
    item = _preflight(_scope(preview), capabilities=frozenset({GraphCapability.USERS_READ}))
    assert item.eligibility is TargetEligibility.BLOCKED_PERMISSION
    assert item.current_state == "Assign: 1 missing · 0 already assigned"
    assert item.planned_change == "Assign 1 packages · Remove 0 packages"
    assert "Sessions active" not in (item.current_state or "")
