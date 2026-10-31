"""Tests for recoverable Entra user deletion (Checkpoint F.1)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.actions.definitions import (
    ACTION_DELETE_USERS,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.models import RiskLevel
from mono365.actions.operations_delete_users import execute_delete_user
from mono365.actions.plan import ActionPlan, ActionPlanTarget, ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_delete_policy import (
    assess_privileged_role_protection,
    delete_user_block_reason,
)
from mono365.actions.user_delete_preview import delete_users_confirm_token
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.graph.group_membership_read import DirectGroupMembershipReadResult
from mono365.ui.action_workflow import ActionConfirmDialog

OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)


def _session(*, caps: frozenset[GraphCapability] | None = None) -> GraphSession:
    granted = caps or capabilities_for_action(ACTION_DELETE_USERS)
    return GraphSession(
        tenant_id=TENANT,
        account_name="Operator",
        username="operator@contoso.com",
        home_account_id="home",
        granted_capabilities=granted,
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR_ID,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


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


def _action_target(**kwargs) -> ActionTarget:
    defaults = {
        "target_type": "user",
        "object_id": TARGET_ID,
        "display_name": "Target User",
        "user_principal_name": "target@contoso.com",
        "origin": ActionTargetOrigin.MANUAL_LIVE,
        "live_user": _live_user(),
    }
    defaults.update(kwargs)
    return ActionTarget(**defaults)


def _delete_plan_target(**kwargs) -> ActionPlanTarget:
    defaults = {
        "target": _action_target(),
        "eligibility": TargetEligibility.ELIGIBLE,
        "live_state": "Resolved · Member",
        "current_state": "Member · Enabled",
        "planned_change": "Delete user (recoverable)",
    }
    defaults.update(kwargs)
    return ActionPlanTarget(**defaults)


def test_action_registered_as_destructive() -> None:
    registry = build_default_registry()
    definition = registry.get(ACTION_DELETE_USERS)
    assert definition.risk_level is RiskLevel.DESTRUCTIVE
    assert definition.supports_bulk is True
    assert GraphCapability.USER_DELETE in capabilities_for_action(ACTION_DELETE_USERS)
    assert GraphCapability.GROUP_MEMBERS_READ in capabilities_for_action(ACTION_DELETE_USERS)
    assert GraphCapability.ROLE_ELIGIBILITY_READ in capabilities_for_action(
        ACTION_DELETE_USERS
    )
    assert GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ in capabilities_for_action(
        ACTION_DELETE_USERS
    )


def test_delete_user_block_reason_self_sync_and_role_permission() -> None:
    assert delete_user_block_reason(
        _live_user(),
        operator_object_id=TARGET_ID,
        target_object_id=TARGET_ID,
        client=None,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert (
        delete_user_block_reason(
            _live_user(on_premises_sync_enabled=True),
            operator_object_id=OPERATOR_ID,
            target_object_id=TARGET_ID,
            client=None,
            granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
        )
        == "On-premises synchronized accounts cannot be deleted through Mono365."
    )
    missing_role_read = capabilities_for_action(ACTION_DELETE_USERS) - {
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
    }
    reason = delete_user_block_reason(
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        client=None,
        granted_capabilities=missing_role_read,
    )
    assert reason is not None
    assert "RoleManagement.Read.Directory" in reason


def test_privileged_role_assignment_blocks_delete(monkeypatch) -> None:
    from mono365.actions.offboarding_advanced_inventory import (
        DirectoryRoleAssignmentInventory,
    )

    assignment = DirectoryRoleAssignmentInventory(
        assignment_id="asg-1",
        role_definition_id="role-1",
        display_name="Global Administrator",
    )

    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: ([assignment], True, None),
    )
    reason = delete_user_block_reason(
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        client=MagicMock(),
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert reason is not None
    assert "directory role" in reason.casefold()


def test_confirm_token_is_case_sensitive(qapp) -> None:
    plan = ActionPlan(
        operation_id="op-1",
        action_id=ACTION_DELETE_USERS,
        action_label="Delete users",
        tenant_id=TENANT,
        operator=_session().operator,
        created_at=NOW,
        targets=(_delete_plan_target(),),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert delete_users_confirm_token(plan) == "DELETE 1 USER"
    assert delete_users_confirm_token(plan) != "delete 1 user"
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-1",
        payload=None,
        location=None,
        retry_after=None,
    )
    users = MagicMock()
    users.get.side_effect = GraphNotFoundError(
        MagicMock(status=404, code="Request_ResourceNotFound", message="missing", request_id=None)
    )
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "SUCCEEDED"
    assert result.verification.name == "VERIFIED_SUCCESS"
    mutation.delete_user.assert_called_once_with(TARGET_ID)
    assert mutation.delete_user.call_count == 1


def test_execute_delete_user_permission_failed(qapp) -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphPermissionError(
        MagicMock(status=403, code="Forbidden", message="blocked", request_id="req-403")
    )
    users = MagicMock()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "FAILED"
    users.get.assert_not_called()


def test_execute_delete_user_http_404_on_delete_failed(qapp) -> None:
    from mono365.graph.errors import GraphRequestError

    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphRequestError(
        MagicMock(status=404, code="Request_ResourceNotFound", message="gone", request_id="r")
    )
    users = MagicMock()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "FAILED"
    users.get.assert_not_called()


def test_execute_delete_user_network_ambiguity_is_uncertain_without_get(qapp) -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphNetworkError(
        MagicMock(status=None, code="network_error", message="timeout", request_id="req-net")
    )
    users = MagicMock()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "UNCERTAIN"
    users.get.assert_not_called()


def test_execute_delete_user_204_user_still_present_is_acknowledged(qapp) -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-1",
        payload=None,
        location=None,
        retry_after=None,
    )
    users = MagicMock()
    users.get.return_value = _live_user()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "SUCCEEDED"
    assert result.verification.name == "ACKNOWLEDGED_DELAYED"


def test_mutation_delete_user_rejects_path_injection() -> None:
    auth = MagicMock()
    client = GraphMutationClient(auth)
    with pytest.raises(ValueError, match="must not contain a path"):
        client.delete_user("../directory/deletedItems/x")


def test_mutation_module_has_no_permanent_deleted_items_delete() -> None:
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "mono365/graph/mutation.py"
    text = source.read_text(encoding="utf-8")
    assert "deletedItems" not in text


def test_assess_privileged_role_protection_fail_closed_without_client() -> None:
    assessment = assess_privileged_role_protection(
        None,
        TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.block_reason is not None


def test_execute_delete_user_http_204_verified(qapp) -> None:
    from PyQt6.QtWidgets import QDialogButtonBox

    plan = ActionPlan(
        operation_id="op-2",
        action_id=ACTION_DELETE_USERS,
        action_label="Delete users",
        tenant_id=TENANT,
        operator=_session().operator,
        created_at=NOW,
        targets=(
            _delete_plan_target(),
            _delete_plan_target(
                target=_action_target(
                    object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                    user_principal_name="other@contoso.com",
                    live_user=_live_user(
                        id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                        user_principal_name="other@contoso.com",
                    ),
                ),
            ),
            _delete_plan_target(
                target=_action_target(
                    object_id="dddddddd-dddd-4ddd-8ddd-dddddddddddd",
                    user_principal_name="third@contoso.com",
                    live_user=_live_user(
                        id="dddddddd-dddd-4ddd-8ddd-dddddddddddd",
                        user_principal_name="third@contoso.com",
                    ),
                ),
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert delete_users_confirm_token(plan) == "DELETE 3 USERS"
    dialog = ActionConfirmDialog(plan)
    buttons = dialog.findChild(QDialogButtonBox)
    assert buttons is not None
    execute = buttons.button(QDialogButtonBox.StandardButton.Yes)
    assert execute is not None
    assert not execute.isEnabled()
    dialog._typed.setText("DELETE 3 USERS")
    assert execute.isEnabled()


def test_engine_blocks_self_delete_in_preflight(qapp, monkeypatch) -> None:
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
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    target = ActionTarget(
        target_type="user",
        object_id=OPERATOR_ID,
        display_name="Operator",
        user_principal_name="operator@contoso.com",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=_live_user(id=OPERATOR_ID, user_principal_name="operator@contoso.com"),
    )
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user(
        id=OPERATOR_ID,
        user_principal_name="operator@contoso.com",
    )
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=users,
        graph_client=MagicMock(),
    )
    assert not preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.BLOCKED_SELF_DISABLE


def test_engine_preflight_blocks_cross_tenant_session(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_delete_plan_target(),))
    other_session = GraphSession(
        tenant_id="22222222-2222-4222-8222-222222222222",
        account_name=session.account_name,
        username=session.username,
        home_account_id=session.home_account_id,
        granted_capabilities=session.granted_capabilities,
        connected_at=session.connected_at,
        operator=session.operator,
        auth_provider=session.auth_provider,
    )
    plan, preflight = engine.run_preflight(
        plan,
        other_session,
        users=MagicMock(),
        graph_client=MagicMock(),
    )
    assert not preflight.ready_for_preview
    assert "tenant" in (preflight.blocked_reason or "").casefold()


def test_engine_execute_revalidation_blocks_without_delete(qapp, monkeypatch) -> None:
    from mono365.actions.user_delete_policy import (
        UserDeleteBlockCode,
        UserDeleteProtectionAssessment,
    )

    monkeypatch.setattr(
        "mono365.actions.user_delete_execution.assess_user_delete_protection",
        lambda *_a, **_k: UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DIRECT_DIRECTORY_ROLE,
            block_reason="Privileged administrator protection",
        ),
    )
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_delete_plan_target(),)).with_status(
        ActionStatus.PREVIEW_READY
    )
    plan = engine.mark_confirmed(plan)
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.return_value = _live_user()
    auth_ops = MagicMock()
    _finished, execution, _creds = engine.execute(
        plan,
        session,
        mutation,
        users,
        auth_ops=auth_ops,
        graph_client=MagicMock(),
    )
    mutation.delete_user.assert_not_called()
    assert execution.target_results[0].outcome.name == "BLOCKED"


def test_identity_delete_users_button_enabled(qapp, tmp_path) -> None:
    from mono365.core.paths import AppPaths
    from mono365.core.settings import SettingsStore
    from mono365.ui.main_window import MainWindow
    from PyQt6.QtWidgets import QPushButton

    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    buttons = {
        button.text(): button
        for button in window._identities_view.findChildren(QPushButton)
    }
    assert buttons["Delete users"].isEnabled()
