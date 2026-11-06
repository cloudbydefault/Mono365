import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QThreadPool

from mono365.actions.audit import ActionAuditStore
from mono365.actions.credential_policy import reset_password_block_reason
from mono365.actions.definitions import (
    ACTION_CREATE_TAP,
    ACTION_RESET_PASSWORD,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.actions.operations_credentials import execute_create_tap, execute_reset_password
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.models import RiskLevel
from mono365.graph.auth_operations import (
    AuthOperationPollResult,
    AuthOperationStatus,
    GraphAuthOperations,
    password_reset_path,
    relative_password_reset_operation_path,
    tap_create_path,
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
LOCATION = (
    f"https://graph.microsoft.com/v1.0/users/{TARGET}/authentication/operations/op1"
    "?aadgdc=X&aadgsu=Y"
)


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


def _reset_post_result(**kwargs) -> GraphMutationResult:
    defaults = {
        "success": True,
        "status": 202,
        "request_id": "rid",
        "payload": None,
        "location": LOCATION,
    }
    defaults.update(kwargs)
    return GraphMutationResult(**defaults)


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


def test_synced_user_password_reset_not_blocked() -> None:
    reason = reset_password_block_reason(
        _user(on_premises_sync_enabled=True),
        operator_object_id=OPERATOR,
        target_object_id=TARGET,
    )
    assert reason is None


def test_location_preserves_query_and_validates_user() -> None:
    relative = relative_password_reset_operation_path(
        LOCATION,
        expected_user_object_id=TARGET,
    )
    assert relative == (
        f"/users/{TARGET}/authentication/operations/op1?aadgdc=X&aadgsu=Y"
    )


def test_location_rejects_untrusted_host() -> None:
    with pytest.raises(ValueError, match="host"):
        relative_password_reset_operation_path(
            "https://evil.example/v1.0/users/u/authentication/operations/op",
            expected_user_object_id="u",
        )


def test_location_rejects_wrong_operation_shape() -> None:
    with pytest.raises(ValueError, match="password-reset"):
        relative_password_reset_operation_path(
            f"https://graph.microsoft.com/v1.0/users/{TARGET}/authentication/methods/x/resetPassword",
            expected_user_object_id=TARGET,
        )


def test_location_accepts_explicit_https_port_443() -> None:
    location = (
        f"https://graph.microsoft.com:443/v1.0/users/{TARGET}/authentication/"
        "operations/op1?aadgdc=X"
    )
    relative = relative_password_reset_operation_path(
        location,
        expected_user_object_id=TARGET,
    )
    assert relative.endswith("?aadgdc=X")


def test_location_rejects_nonstandard_port() -> None:
    with pytest.raises(ValueError, match="port"):
        relative_password_reset_operation_path(
            f"https://graph.microsoft.com:444/v1.0/users/{TARGET}/authentication/operations/op1",
            expected_user_object_id=TARGET,
        )


def test_location_rejects_user_mismatch() -> None:
    with pytest.raises(ValueError, match="does not match"):
        relative_password_reset_operation_path(
            LOCATION,
            expected_user_object_id="00000000-0000-4000-8000-000000000000",
        )


def test_poll_passes_query_path_and_honors_retry_after() -> None:
    sleeps: list[float] = []
    client = MagicMock()
    client.get.return_value = {"status": "succeeded"}
    ops = GraphAuthOperations(client, sleep=sleeps.append, max_wait_seconds=30.0)
    result = ops.poll_until_terminal(
        LOCATION,
        expected_user_object_id=TARGET,
        initial_retry_after=4.0,
    )
    assert result.status is AuthOperationStatus.SUCCEEDED
    assert sleeps == [4.0]
    client.get.assert_called_once_with(
        f"/users/{TARGET}/authentication/operations/op1?aadgdc=X&aadgsu=Y",
        capability=GraphCapability.USER_RESET_PASSWORD,
    )


def test_reset_case_a_verified_success() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result()
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    outcome = execute_reset_password(
        _target(), mutation, auth_ops, operation_id="op-1", new_password=SENTINEL
    )
    auth_ops.poll_until_terminal.assert_called_once_with(
        LOCATION,
        expected_user_object_id=TARGET,
        initial_retry_after=None,
    )
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS
    assert outcome.result.safe_error == "Temporary password generated and shown securely."
    assert outcome.credential is not None
    assert outcome.credential.secret_value == SENTINEL


def test_reset_case_b_acknowledged_delayed() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result()
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.RUNNING,
        "Password reset was accepted and is still processing.",
    )
    outcome = execute_reset_password(
        _target(), mutation, auth_ops, operation_id="op-1", new_password=SENTINEL
    )
    assert outcome.result.verification is VerificationState.ACKNOWLEDGED_DELAYED
    assert outcome.credential is not None
    assert "processing" in (outcome.result.safe_error or "").casefold()


def test_reset_case_c_unverified_poll_unknown() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result()
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.UNKNOWN,
        "Password reset status could not be verified.",
    )
    outcome = execute_reset_password(
        _target(), mutation, auth_ops, operation_id="op-1", new_password=SENTINEL
    )
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN
    assert outcome.result.verification is VerificationState.UNCERTAIN
    assert outcome.credential is not None
    assert outcome.credential.status_note is not None
    assert "could not be verified" in outcome.credential.status_note.casefold()


def test_reset_case_c_no_location_with_password() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result(location=None)
    outcome = execute_reset_password(
        _target(),
        mutation,
        MagicMock(),
        operation_id="op-1",
        new_password=SENTINEL,
    )
    assert outcome.result.verification is VerificationState.ACKNOWLEDGED_DELAYED
    assert outcome.credential is not None


def test_reset_case_e_lro_failed_discards_password() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result()
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.FAILED,
        "Password reset failed.",
    )
    outcome = execute_reset_password(
        _target(), mutation, auth_ops, operation_id="op-1", new_password=SENTINEL
    )
    assert outcome.result.outcome is TargetOutcome.FAILED
    assert outcome.credential is None


def test_reset_passes_retry_after_to_poller() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result(retry_after=7.5)
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    execute_reset_password(
        _target(), mutation, auth_ops, operation_id="op-1", new_password=SENTINEL
    )
    auth_ops.poll_until_terminal.assert_called_once_with(
        LOCATION,
        expected_user_object_id=TARGET,
        initial_retry_after=7.5,
    )


def test_password_reset_endpoint_and_secret_extraction() -> None:
    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result()
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    outcome = execute_reset_password(
        _target(),
        mutation,
        auth_ops,
        operation_id="op-1",
        new_password=SENTINEL,
    )
    path = mutation.post.call_args.args[0]
    assert password_reset_path(TARGET).endswith(
        "28c10230-6103-485e-b985-444c60001490/resetPassword"
    )
    assert path == password_reset_path(TARGET)
    assert mutation.post.call_args.kwargs["json_body"] == {"newPassword": SENTINEL}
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
        new_password=SENTINEL,
    )
    assert outcome.credential is not None
    assert outcome.result.outcome.value == "uncertain"


def test_tap_creation_extracts_secret() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=201,
        request_id="rid",
        payload={
            "temporaryAccessPass": SENTINEL,
            "lifetimeInMinutes": 60,
            "isUsableOnce": True,
            "startDateTime": "2026-10-30T12:00:00Z",
            "createdDateTime": "2026-10-30T12:00:00Z",
        },
    )
    outcome = execute_create_tap(
        _target(),
        mutation,
        operation_id="op-1",
        lifetime_minutes=60,
        is_usable_once=True,
    )
    assert mutation.post.call_args.args[0] == tap_create_path(TARGET)
    assert mutation.post.call_args.kwargs["json_body"] == {
        "lifetimeInMinutes": 60,
        "isUsableOnce": True,
    }
    assert outcome.credential is not None
    assert outcome.credential.kind is EphemeralCredentialKind.TEMPORARY_ACCESS_PASS
    assert outcome.credential.secret_value == SENTINEL
    assert outcome.credential.expires_at is not None
    assert outcome.credential.expires_at.tzinfo is not None


def test_sentinel_pipeline_through_executor_audit_and_action_center(
    qapp, tmp_path: Path
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mono365.ui.views.action_center import ActionCenterView
    from mono365.ui.views.activity import ActivityView

    mutation = MagicMock()
    mutation.post.return_value = _reset_post_result()
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    finished, execution, credentials = ActionEngine(
        build_default_registry(), clock=lambda: NOW
    ).execute(
        _executable_reset_plan(),
        _graph_session(),
        mutation,
        MagicMock(),
        auth_ops=auth_ops,
        password_reset_by_target={TARGET: SENTINEL},
    )
    assert credentials[0].secret_value == SENTINEL
    assert SENTINEL not in repr(finished)
    assert SENTINEL not in repr(execution)
    for result in execution.target_results:
        assert SENTINEL not in repr(result)
        assert SENTINEL not in str(result.safe_error or "")

    store = ActionAuditStore(tmp_path / "activity_audit.jsonl")
    store.append_execution(finished, execution)
    audit_text = store.path.read_text(encoding="utf-8")
    assert SENTINEL not in audit_text

    center = ActionCenterView()
    center.show_plan(finished, None, execution=execution)
    table_text = " ".join(
        center._results.item(row, col).text()
        for row in range(center._results.rowCount())
        for col in range(center._results.columnCount())
        if center._results.item(row, col) is not None
    )
    assert SENTINEL not in table_text
    assert "shown securely" in table_text

    activity = ActivityView(store)
    activity.refresh()
    pool = QThreadPool.globalInstance()
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and activity._tree.topLevelItemCount() == 0:
        pool.waitForDone(50)
        qapp.processEvents()
    assert activity._tree.topLevelItemCount() > 0

    def _tree_plain_text(tree) -> str:
        chunks: list[str] = []

        def walk(item) -> None:
            for col in range(tree.columnCount()):
                chunks.append(item.text(col))
            for i in range(item.childCount()):
                walk(item.child(i))

        for i in range(tree.topLevelItemCount()):
            walk(tree.topLevelItem(i))
        return " ".join(chunks)

    activity_text = _tree_plain_text(activity._tree)
    assert SENTINEL not in activity_text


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


def _graph_session():
    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.models import GraphSession

    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.USER_RESET_PASSWORD}),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _executable_reset_plan() -> ActionPlan:
    target = _target()
    return ActionPlan(
        operation_id="pipeline-op",
        action_id=ACTION_RESET_PASSWORD,
        action_label="Reset password",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Cloud-managed account",
                current_state="Cloud-managed account",
                planned_change="Reset password",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.EXECUTING,
        required_capabilities=capabilities_for_action(ACTION_RESET_PASSWORD),
        confirmed=True,
        execution_started=True,
    )
