import json
import logging
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mono365.actions.audit import ActionAuditStore
from mono365.actions.credential_policy import reset_password_block_reason
from mono365.actions.definitions import (
    ACTION_CREATE_TAP,
    ACTION_RESET_PASSWORD,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.ephemeral import EphemeralCredentialKind
from mono365.actions.operations_credentials import execute_create_tap, execute_reset_password
from mono365.actions.plan import ActionPlanTarget, ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_operations import (
    AuthOperationPollResult,
    AuthOperationStatus,
    GraphAuthOperations,
    password_reset_path,
    tap_create_path,
    validate_operation_location,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphNetworkError, GraphErrorDetails
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationResult

SENTINEL = "SUPER_SECRET_MUST_NEVER_APPEAR"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 25, 12, 0)


def _user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET,
        "display_name": "Adele Vance",
        "user_principal_name": "adele@example.test",
        "mail": None,
        "account_enabled": True,
        "user_type": "Member",
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _target(user: LiveUser | None = None) -> ActionTarget:
    live = user or _user()
    return ActionTarget(
        target_type="user",
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=live,
    )


def test_registry_includes_credential_actions() -> None:
    registry = build_default_registry()
    assert registry.get(ACTION_RESET_PASSWORD).label == "Reset password"
    assert registry.get(ACTION_CREATE_TAP).label == "Temporary Access Pass"


def test_capability_mapping() -> None:
    assert capabilities_for_action(ACTION_RESET_PASSWORD) == frozenset(
        {GraphCapability.USER_RESET_PASSWORD}
    )
    assert capabilities_for_action(ACTION_CREATE_TAP) == frozenset(
        {GraphCapability.USER_TAP_READWRITE}
    )


def test_synced_user_password_reset_blocked() -> None:
    reason = reset_password_block_reason(
        _user(on_premises_sync_enabled=True),
        operator_object_id=OPERATOR,
        target_object_id=TARGET,
    )
    assert reason is not None
    assert "on-premises" in reason


def test_password_reset_endpoint_and_secret_extraction() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="rid",
        payload={"newPassword": SENTINEL},
        location="https://graph.microsoft.com/v1.0/users/x/authentication/operations/1",
    )
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    outcome = execute_reset_password(
        _target(),
        mutation,
        auth_ops,
        operation_id="op-1",
    )
    path = mutation.post.call_args.args[0]
    assert password_reset_path(TARGET).endswith("28c10230-6103-485e-b985-444c60001490/resetPassword")
    assert path == password_reset_path(TARGET)
    assert mutation.post.call_args.kwargs["json_body"] == {}
    assert outcome.credential is not None
    assert outcome.credential.secret_value == SENTINEL
    assert SENTINEL not in repr(outcome.credential)
    assert outcome.result.requested_change == "Reset password"


def test_password_reset_network_ambiguity_is_uncertain() -> None:
    mutation = MagicMock()
    mutation.post.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network_error", "offline")
    )
    outcome = execute_reset_password(
        _target(),
        mutation,
        MagicMock(),
        operation_id="op-1",
    )
    assert outcome.credential is None
    assert outcome.result.outcome.value == "uncertain"


def test_tap_creation_extracts_secret() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=201,
        request_id="rid",
        payload={"temporaryAccessPass": SENTINEL, "lifetimeInMinutes": 60, "isUsableOnce": True},
    )
    outcome = execute_create_tap(_target(), mutation, operation_id="op-1")
    assert mutation.post.call_args.args[0] == tap_create_path(TARGET)
    assert outcome.credential is not None
    assert outcome.credential.kind is EphemeralCredentialKind.TEMPORARY_ACCESS_PASS
    assert outcome.credential.secret_value == SENTINEL


def test_validate_operation_location_rejects_untrusted_host() -> None:
    with pytest.raises(ValueError):
        validate_operation_location("https://evil.example/operations/1")


def test_audit_json_never_contains_sentinel(tmp_path: Path) -> None:
    from mono365.actions.plan import (
        ActionExecutionResult,
        ActionPlan,
        ActionTargetResult,
        TargetOutcome,
        VerificationState,
    )
    from mono365.actions.models import RiskLevel

    plan = ActionPlan(
        operation_id="op-1",
        action_id=ACTION_RESET_PASSWORD,
        action_label="Reset password",
        tenant_id=TENANT,
        operator=OperatorIdentity(OPERATOR, "Admin", "admin@example.test", None),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.SUCCEEDED,
        required_capabilities=capabilities_for_action(ACTION_RESET_PASSWORD),
    )
    execution = ActionExecutionResult(
        operation_id="op-1",
        action_id=ACTION_RESET_PASSWORD,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=_target(),
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="Reset password",
                safe_error="Temporary password generated and shown securely.",
            ),
        ),
        completed_at=NOW,
    )
    store = ActionAuditStore(tmp_path / "activity_audit.jsonl")
    store.append_execution(plan, execution)
    text = store.path.read_text(encoding="utf-8")
    assert SENTINEL not in text


def test_mutation_logging_never_contains_sentinel(caplog) -> None:
    from mono365.graph.mutation import GraphMutationClient

    class FakeAuth:
        def acquire_access_token(self, capabilities, *, force_refresh=False):
            return "token"

    class FakeHttp:
        def post(self, url, **kwargs):
            return type(
                "Resp",
                (),
                {
                    "status_code": 202,
                    "headers": {"request-id": "rid"},
                    "content": json.dumps({"newPassword": SENTINEL}).encode(),
                    "json": lambda self: {"newPassword": SENTINEL},
                },
            )()

    client = GraphMutationClient(FakeAuth(), http=FakeHttp())
    with caplog.at_level(logging.INFO):
        result = client.post(
            password_reset_path(TARGET),
            capability=GraphCapability.USER_RESET_PASSWORD,
            json_body={},
        )
    assert result.payload is not None
    assert SENTINEL not in caplog.text
    assert SENTINEL not in repr(result)
