"""Checkpoint F.1.3: delete verification outcomes and strict collection parsing."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.actions.definitions import ACTION_DELETE_USERS, build_default_registry, capabilities_for_action
from mono365.actions.engine import ActionEngine
from mono365.actions.operations_delete_users import execute_delete_user
from mono365.actions.plan import ActionPlanTarget, ActionStatus, TargetEligibility, TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_delete_policy import UserDeleteBlockCode, assess_user_delete_protection
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TENANT = "11111111-1111-4111-8111-111111111111"


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET_ID,
        display_name="User",
        user_principal_name="user@contoso.com",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            id=TARGET_ID,
            display_name="User",
            user_principal_name="user@contoso.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
            external_user_state=None,
            on_premises_sync_enabled=False,
        ),
    )


def _mutation_204() -> GraphMutationClient:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-del",
        payload=None,
        location=None,
        retry_after=None,
    )
    return mutation


def test_delete_204_get_404_is_verified_success(qapp) -> None:
    users = MagicMock()
    users.get.side_effect = GraphNotFoundError(
        MagicMock(status=404, code="Request_ResourceNotFound", message="missing", request_id=None)
    )
    result = execute_delete_user(_target(), _mutation_204(), users)
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification.name == "VERIFIED_SUCCESS"


def test_delete_204_get_still_present_is_acknowledged(qapp) -> None:
    users = MagicMock()
    users.get.return_value = _target().live_user
    result = execute_delete_user(_target(), _mutation_204(), users)
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification.name == "ACKNOWLEDGED_DELAYED"
    assert "HTTP 204" in (result.safe_error or "")


def test_delete_204_get_network_error_is_acknowledged_not_uncertain(qapp) -> None:
    users = MagicMock()
    users.get.side_effect = GraphNetworkError(
        MagicMock(status=None, code="network_error", message="timeout", request_id="r1")
    )
    result = execute_delete_user(_target(), _mutation_204(), users)
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification.name == "ACKNOWLEDGED_DELAYED"
    assert "verification" in (result.safe_error or "").casefold()
    assert "uncertain" not in (result.safe_error or "").casefold()


def test_delete_204_get_permission_error_is_acknowledged(qapp) -> None:
    users = MagicMock()
    users.get.side_effect = GraphPermissionError(
        MagicMock(status=403, code="Forbidden", message="denied", request_id="r2")
    )
    result = execute_delete_user(_target(), _mutation_204(), users)
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification.name == "ACKNOWLEDGED_DELAYED"


def test_delete_network_before_response_stays_uncertain(qapp) -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.side_effect = GraphNetworkError(
        MagicMock(status=None, code="network_error", message="timeout", request_id="r3")
    )
    users = MagicMock()
    result = execute_delete_user(_target(), mutation, users)
    assert result.outcome is TargetOutcome.UNCERTAIN
    users.get.assert_not_called()


def test_strict_collection_missing_value_is_incomplete(qapp) -> None:
    client = MagicMock()
    client.get.return_value = {"not_value": []}
    rows, complete = fetch_collection_pages(
        client,
        "/roleManagement/directory/roleAssignments",
        capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        strict_collection=True,
    )
    assert rows == ()
    assert complete is False


def test_strict_collection_malformed_entry_is_incomplete(qapp) -> None:
    client = MagicMock()
    client.get.return_value = {"value": ["not-a-dict"]}
    rows, complete = fetch_collection_pages(
        client,
        "/test",
        capability=GraphCapability.USERS_READ,
        strict_collection=True,
    )
    assert rows == ()
    assert complete is False


def test_strict_collection_empty_list_is_complete(qapp) -> None:
    client = MagicMock()
    client.get.return_value = {"value": []}
    rows, complete = fetch_collection_pages(
        client,
        "/test",
        capability=GraphCapability.USERS_READ,
        strict_collection=True,
    )
    assert rows == ()
    assert complete is True


def test_malformed_role_collection_blocks_delete_without_mutation(qapp) -> None:
    client = MagicMock()

    def graph_get(path, **kwargs):
        safe = str(path)
        if "roleAssignments" in safe:
            return {"value": None}
        if "roleEligibilitySchedules" in safe:
            return {"value": []}
        if "eligibilityScheduleInstances" in safe:
            return {"value": []}
        if "memberOf" in safe:
            return {"value": []}
        if "/groups/" in safe:
            return {"isAssignableToRole": False, "id": "g", "displayName": "G", "mailEnabled": False, "securityEnabled": True}
        return {"value": []}

    client.get.side_effect = graph_get

    assessment = assess_user_delete_protection(
        client,
        _target().live_user,
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.DISCOVERY_INCOMPLETE

    from datetime import datetime, timezone

    session = GraphSession(
        tenant_id=TENANT,
        account_name="Op",
        username="op@contoso.com",
        home_account_id="home",
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
        connected_at=datetime(2026, 10, 31, tzinfo=timezone.utc),
        operator=OperatorIdentity(
            object_id=OPERATOR_ID,
            display_name="Op",
            user_principal_name="op@contoso.com",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    engine = ActionEngine(build_default_registry())
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=_target(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    plan = plan.with_status(ActionStatus.PREVIEW_READY)
    plan = engine.mark_confirmed(plan)
    mutation = _mutation_204()
    users = MagicMock()
    users.get.return_value = _target().live_user
    auth_ops = MagicMock()
    _finished, execution, _ = engine.execute(
        plan,
        session,
        mutation,
        users,
        auth_ops=auth_ops,
        graph_client=client,
    )
    mutation.delete_user.assert_not_called()
    assert execution.target_results[0].outcome is TargetOutcome.BLOCKED
