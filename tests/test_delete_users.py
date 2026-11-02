"""Tests for recoverable Entra user deletion (soft delete)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QDialogButtonBox

from mono365.actions.definitions import (
    ACTION_DELETE_USERS,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import ActionEngine, _plan_targets_from_action_targets
from mono365.actions.models import RiskLevel
from mono365.actions.operations_delete_users import execute_delete_user
from mono365.actions.plan import ActionPlan, ActionPlanTarget, ActionStatus, TargetEligibility
from mono365.actions.resolution import NOT_FOUND_MESSAGE
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_delete_policy import delete_user_block_reason
from mono365.actions.user_delete_preview import delete_users_confirm_token
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability, scope_for
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError, GraphRequestError
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity, LiveTargetResolution, ResolutionStatus
from mono365.targets.models import TargetIdentity, TargetType
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.ui.action_workflow import ActionConfirmDialog

OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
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


def _unresolved_delete_plan_target(**kwargs) -> ActionPlanTarget:
    """Plan row as produced by `_plan_targets_from_action_targets` after live resolution."""
    target = _action_target(**kwargs)
    return ActionPlanTarget(
        target=target,
        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
        live_state="Unresolved",
        current_state="—",
        planned_change="—",
        block_reason=target.resolution_error,
    )


def test_action_requires_only_user_read_and_delete_scopes() -> None:
    registry = build_default_registry()
    definition = registry.get(ACTION_DELETE_USERS)
    assert definition.risk_level is RiskLevel.DESTRUCTIVE
    assert definition.supports_bulk is True
    caps = capabilities_for_action(ACTION_DELETE_USERS)
    assert caps == frozenset(
        {GraphCapability.USER_DELETE, GraphCapability.USERS_READ}
    )
    assert set(definition.required_graph_scopes) == {
        scope_for(GraphCapability.USER_DELETE),
        scope_for(GraphCapability.USERS_READ),
    }


def test_delete_user_block_reason_self_and_sync() -> None:
    assert delete_user_block_reason(
        _live_user(),
        operator_object_id=TARGET_ID,
        target_object_id=TARGET_ID,
    )
    assert (
        delete_user_block_reason(
            _live_user(on_premises_sync_enabled=True),
            operator_object_id=OPERATOR_ID,
            target_object_id=TARGET_ID,
        )
        == "On-premises synchronized accounts cannot be deleted through Mono365."
    )


def test_confirm_token_and_dialog_cancellation(qapp) -> None:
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
    dialog = ActionConfirmDialog(plan)
    execute = dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Yes
    )
    assert execute is not None
    assert not execute.isEnabled()
    dialog._typed.setText("DELETE 1 USER")
    assert execute.isEnabled()
    dialog.reject()
    assert dialog.result() != dialog.DialogCode.Accepted


def test_single_user_delete_http_204_verified() -> None:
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


def test_execute_delete_user_http_403_shows_helpful_guidance() -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphPermissionError(
        MagicMock(
            status=403,
            code="Authorization_RequestDenied",
            message="Insufficient privileges to complete the operation.",
            request_id="req-403",
        )
    )
    users = MagicMock()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "FAILED"
    assert result.request_id == "req-403"
    assert result.step_label == "Deletion denied · HTTP 403"
    detail = result.safe_error or ""
    assert detail.startswith(
        "Deletion denied by Microsoft Graph (HTTP 403)."
    )
    assert "may have a privileged administrator role" in detail
    assert "Assigned roles" in detail
    assert "Graph: Insufficient privileges to complete the operation." in detail
    assert "Request ID: req-403" in detail
    assert "Global Administrator" not in detail
    assert "has a privileged administrator role" not in detail
    users.get.assert_not_called()


def test_execute_delete_user_non_403_permission_error_unchanged() -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphPermissionError(
        MagicMock(
            status=401,
            code="InvalidAuthenticationToken",
            message="Access token expired.",
            request_id="req-401",
        )
    )
    result = execute_delete_user(target, mutation, MagicMock())
    assert result.outcome.name == "FAILED"
    assert result.safe_error == "Access token expired."
    assert result.step_label is None


def test_execute_delete_user_http_404_on_delete_failed_unchanged() -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphRequestError(
        MagicMock(status=404, code="Request_ResourceNotFound", message="gone", request_id="r")
    )
    users = MagicMock()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "FAILED"
    assert result.safe_error == "gone"
    assert result.step_label is None
    users.get.assert_not_called()


def test_execute_delete_user_network_ambiguity_is_uncertain() -> None:
    target = _action_target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphNetworkError(
        MagicMock(status=None, code="network_error", message="timeout", request_id="req-net")
    )
    users = MagicMock()
    result = execute_delete_user(target, mutation, users)
    assert result.outcome.name == "UNCERTAIN"
    users.get.assert_not_called()


def test_execute_delete_user_204_user_still_present_is_acknowledged() -> None:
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


def test_bulk_confirm_token_requires_exact_count(qapp) -> None:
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
                    object_id=OTHER_ID,
                    user_principal_name="other@contoso.com",
                    live_user=_live_user(
                        id=OTHER_ID,
                        user_principal_name="other@contoso.com",
                    ),
                ),
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert delete_users_confirm_token(plan) == "DELETE 2 USERS"


def test_engine_bulk_execute_partial_failure(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            _delete_plan_target(),
            _delete_plan_target(
                target=_action_target(
                    object_id=OTHER_ID,
                    display_name="Other",
                    user_principal_name="other@contoso.com",
                    live_user=_live_user(
                        id=OTHER_ID,
                        display_name="Other",
                        user_principal_name="other@contoso.com",
                    ),
                ),
            ),
        )
    ).with_status(ActionStatus.PREVIEW_READY)
    plan = engine.mark_confirmed(plan)
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    verification_pass = {TARGET_ID.casefold(): False, OTHER_ID.casefold(): False}

    def get_user(object_id: str):
        key = object_id.casefold()
        if key == TARGET_ID.casefold():
            if verification_pass[key]:
                raise GraphNotFoundError(
                    MagicMock(status=404, code="NotFound", message="gone", request_id=None)
                )
            return _live_user()
        if key == OTHER_ID.casefold():
            return _live_user(
                id=OTHER_ID,
                display_name="Other",
                user_principal_name="other@contoso.com",
            )
        raise GraphNotFoundError(
            MagicMock(status=404, code="NotFound", message="gone", request_id=None)
        )

    def delete_side_effect(object_id: str):
        if object_id.casefold() == TARGET_ID.casefold():
            verification_pass[TARGET_ID.casefold()] = True
            return GraphMutationResult(
                success=True,
                status=204,
                request_id="ok",
                payload=None,
                location=None,
                retry_after=None,
            )
        raise GraphPermissionError(
            MagicMock(
                status=403,
                code="Authorization_RequestDenied",
                message="Insufficient privileges to complete the operation.",
                request_id="deny",
            )
        )

    mutation.delete_user.side_effect = delete_side_effect
    users.get.side_effect = get_user
    _finished, execution, _ = engine.execute(
        plan,
        session,
        mutation,
        users,
        auth_ops=MagicMock(),
    )
    assert _finished.status is ActionStatus.PARTIAL
    assert len(execution.target_results) == 2
    outcomes = {item.target.object_id: item.outcome.name for item in execution.target_results}
    assert outcomes[TARGET_ID] == "SUCCEEDED"
    assert outcomes[OTHER_ID] == "FAILED"
    assert mutation.delete_user.call_count == 2
    failed = next(
        item for item in execution.target_results if item.target.object_id == OTHER_ID
    )
    assert failed.step_label == "Deletion denied · HTTP 403"
    assert failed.request_id == "deny"
    assert "Deletion denied by Microsoft Graph (HTTP 403)" in (failed.safe_error or "")
    succeeded = next(
        item for item in execution.target_results if item.target.object_id == TARGET_ID
    )
    assert succeeded.verification.name == "VERIFIED_SUCCESS"


def test_engine_preflight_ready_without_role_permissions(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            _unresolved_delete_plan_target(
                origin=ActionTargetOrigin.MANUAL_LIVE,
                input_token="target@contoso.com",
            ),
        )
    )
    assert plan.targets[0].eligibility is TargetEligibility.BLOCKED_UNRESOLVED
    users = MagicMock()
    users.get.return_value = _live_user()
    plan, preflight = engine.run_preflight(plan, session, users=users)
    assert preflight.ready_for_preview
    assert plan.status is ActionStatus.PREVIEW_READY
    assert plan.targets[0].eligibility is TargetEligibility.ELIGIBLE
    assert plan.targets[0].block_reason is None


def test_engine_blocks_self_delete_in_preflight(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            _unresolved_delete_plan_target(
                object_id=OPERATOR_ID,
                user_principal_name="operator@contoso.com",
                live_user=_live_user(
                    id=OPERATOR_ID,
                    user_principal_name="operator@contoso.com",
                ),
                origin=ActionTargetOrigin.MANUAL_LIVE,
                input_token="operator@contoso.com",
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user(
        id=OPERATOR_ID,
        user_principal_name="operator@contoso.com",
    )
    plan, preflight = engine.run_preflight(plan, session, users=users)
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
    plan, preflight = engine.run_preflight(plan, other_session, users=MagicMock())
    assert not preflight.ready_for_preview
    assert "tenant" in (preflight.blocked_reason or "").casefold()


def test_engine_blocks_missing_user_delete_capability(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session(
        caps=frozenset({GraphCapability.USERS_READ}),
    )
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_unresolved_delete_plan_target(),))
    plan, preflight = engine.run_preflight(plan, session, users=MagicMock())
    assert not preflight.ready_for_preview
    assert scope_for(GraphCapability.USER_DELETE) in (preflight.blocked_reason or "")


def _snapshot_identity() -> TargetIdentity:
    return TargetIdentity(
        TargetType.USER,
        TARGET_ID,
        "Target User",
        "target@contoso.com",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
    )


def test_snapshot_target_preflight_promotes_blocked_unresolved_to_eligible(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    live = _live_user()
    resolver = MagicMock()
    resolver.resolve.return_value = LiveTargetResolution(
        target=_snapshot_identity(),
        status=ResolutionStatus.VERIFIED,
        tenant_id=TENANT,
        resolved_at=NOW,
        evidence={"user": live},
    )
    plan = engine.add_snapshot_targets(plan, (_snapshot_identity(),), resolver)
    assert plan.targets[0].eligibility is TargetEligibility.BLOCKED_UNRESOLVED
    users = MagicMock()
    users.get.return_value = live
    plan, preflight = engine.run_preflight(plan, session, users=users)
    assert preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.ELIGIBLE
    assert plan.targets[0].live_state == "Resolved · Member"


def test_manual_target_preflight_promotes_blocked_unresolved_to_eligible(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            _unresolved_delete_plan_target(
                origin=ActionTargetOrigin.MANUAL_LIVE,
                input_token="target@contoso.com",
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user()
    plan, preflight = engine.run_preflight(plan, session, users=users)
    assert plan.targets[0].eligibility is TargetEligibility.ELIGIBLE
    assert preflight.ready_for_preview


def test_repeat_preflight_keeps_eligible_target(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets((_unresolved_delete_plan_target(),))
    users = MagicMock()
    users.get.return_value = _live_user()
    plan, _ = engine.run_preflight(plan, session, users=users)
    plan, preflight = engine.run_preflight(plan, session, users=users)
    assert preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.ELIGIBLE


def test_synced_user_preflight_stays_blocked(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            _unresolved_delete_plan_target(
                live_user=_live_user(on_premises_sync_enabled=True),
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user(on_premises_sync_enabled=True)
    plan, preflight = engine.run_preflight(plan, session, users=users)
    assert not preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.BLOCKED_EXTERNAL


def test_unresolved_target_preflight_stays_blocked(qapp) -> None:
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    unresolved = ActionTarget(
        target_type="user",
        object_id=None,
        display_name=None,
        user_principal_name="missing@contoso.com",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        resolution_error=NOT_FOUND_MESSAGE,
    )
    plan = plan.with_targets(_plan_targets_from_action_targets((unresolved,)))
    plan, preflight = engine.run_preflight(plan, session, users=MagicMock())
    assert not preflight.ready_for_preview
    assert plan.targets[0].eligibility is TargetEligibility.BLOCKED_UNRESOLVED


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
