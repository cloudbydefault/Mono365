import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import (
    ACTION_DELETE_USERS,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.plan import ActionPlanTarget, ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.group_membership_read import DirectGroupMembershipReadResult
from mono365.graph.capabilities import (
    GraphCapability,
    missing_delegated_permissions_message,
    scope_for,
)
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.ui.views.action_center import ActionCenterView

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _live_user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET_ID,
        "display_name": "Target User",
        "user_principal_name": "target@contoso.com",
        "mail": None,
        "account_enabled": True,
        "user_type": "Member",
        "external_user_state": None,
        "on_premises_sync_enabled": False,
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _session(*, granted=None) -> GraphSession:
    caps = granted if granted is not None else capabilities_for_action(ACTION_DELETE_USERS)
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@contoso.com",
        home_account_id="home-1",
        granted_capabilities=caps,
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR_ID,
            display_name="Admin",
            user_principal_name="admin@contoso.com",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _delete_target() -> ActionPlanTarget:
    return ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id=TARGET_ID,
            display_name="Target User",
            user_principal_name="target@contoso.com",
            origin=ActionTargetOrigin.MANUAL_LIVE,
            live_user=_live_user(),
        ),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="Resolved",
        current_state="Enabled",
        planned_change="Delete user (recoverable)",
    )


def _patch_clean_protection(monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        lambda *_a, **_k: ((), True, None),
    )


def test_missing_delegated_permissions_message_lists_scopes() -> None:
    missing = frozenset(
        {
            GraphCapability.USER_DELETE,
            GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ,
        }
    )
    message = missing_delegated_permissions_message(missing)
    assert message.startswith("Required action permissions are not available:")
    assert scope_for(GraphCapability.USER_DELETE) in message
    assert scope_for(GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ) in message


def test_missing_pim_for_groups_scope_blocks_delete_users_preflight(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    missing_pim = capabilities_for_action(ACTION_DELETE_USERS) - {
        GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ,
    }
    session = _session(granted=missing_pim)
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_delete_target(),))
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=MagicMock(),
        graph_client=MagicMock(),
    )
    assert not preflight.ready_for_preview
    assert preflight.blocked_reason is not None
    assert (
        scope_for(GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ)
        in preflight.blocked_reason
    )
    assert plan.status is ActionStatus.BLOCKED


def test_fully_authorized_delete_users_reaches_preview_ready(qapp, monkeypatch) -> None:
    _patch_clean_protection(monkeypatch)
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_delete_target(),))
    users = MagicMock()
    users.get.return_value = _live_user()
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=users,
        graph_client=MagicMock(),
    )
    assert preflight.ready_for_preview
    assert preflight.blocked_reason is None
    assert plan.status is ActionStatus.PREVIEW_READY


def test_action_center_shows_missing_permission_names(qapp) -> None:
    missing = frozenset({GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ})
    engine = ActionEngine(build_default_registry())
    session = _session(
        granted=capabilities_for_action(ACTION_DELETE_USERS) - missing,
    )
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_delete_target(),))
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=MagicMock(),
        graph_client=MagicMock(),
    )
    view = ActionCenterView()
    view.show_plan(plan, preflight)
    note = view._note.text()
    assert note.startswith("Blocked:")
    assert scope_for(GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ) in note
