"""Checkpoint F.1.4: strict nextLink parsing and verification parse guards."""

from __future__ import annotations

import os
from datetime import datetime, timezone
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
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TENANT = "11111111-1111-4111-8111-111111111111"
VALID_NEXT = (
    "https://graph.microsoft.com/v1.0/roleManagement/directory/roleAssignments?$skiptoken=x"
)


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


@pytest.mark.parametrize(
    "next_link_payload",
    [
        pytest.param(None, id="null"),
        pytest.param("", id="empty_string"),
        pytest.param("   ", id="whitespace"),
        pytest.param(123, id="number"),
        pytest.param([], id="list"),
        pytest.param({}, id="dict"),
    ],
)
def test_strict_next_link_present_but_invalid_is_incomplete(next_link_payload) -> None:
    client = MagicMock()
    client.get.return_value = {"value": [], "@odata.nextLink": next_link_payload}
    rows, complete = fetch_collection_pages(
        client,
        "/test",
        capability=GraphCapability.USERS_READ,
        strict_collection=True,
    )
    assert rows == ()
    assert complete is False


def test_strict_next_link_absent_is_complete() -> None:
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


def test_strict_next_link_valid_continues_pagination() -> None:
    client = MagicMock()
    client.get.side_effect = [
        {"value": [{"id": "a"}], "@odata.nextLink": VALID_NEXT},
        {"value": []},
    ]
    rows, complete = fetch_collection_pages(
        client,
        "/roleManagement/directory/roleAssignments",
        capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        strict_collection=True,
    )
    assert complete is True
    assert len(rows) == 1
    assert client.get.call_count == 2


def test_strict_next_link_untrusted_host_is_incomplete() -> None:
    client = MagicMock()
    client.get.return_value = {
        "value": [],
        "@odata.nextLink": "https://evil.example/v1.0/users",
    }
    rows, complete = fetch_collection_pages(
        client,
        "/test",
        capability=GraphCapability.USERS_READ,
        strict_collection=True,
    )
    assert complete is False


def test_non_strict_invalid_next_link_type_treated_as_complete() -> None:
    client = MagicMock()
    client.get.return_value = {"value": [{"id": "x"}], "@odata.nextLink": 99}
    rows, complete = fetch_collection_pages(
        client,
        "/test",
        capability=GraphCapability.USERS_READ,
        strict_collection=False,
    )
    assert complete is True
    assert len(rows) == 1


def test_delete_204_verification_value_error_is_acknowledged(qapp) -> None:
    users = MagicMock()
    users.get.side_effect = ValueError("malformed user payload")
    result = execute_delete_user(_target(), _mutation_204(), users)
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification.name == "ACKNOWLEDGED_DELAYED"
    assert "verification could not be completed" in (result.safe_error or "").casefold()


def test_malformed_next_link_blocks_delete_protection_e2e(qapp) -> None:
    client = MagicMock()

    def graph_get(path, **kwargs):
        safe = str(path)
        if "roleAssignments" in safe and "skiptoken" not in safe:
            return {"value": [], "@odata.nextLink": ""}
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
