import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.credential_policy import (
    SYNCED_PASSWORD_WRITEBACK_WARNING,
    reset_password_block_reason,
)
from mono365.actions.password_reset_config import (
    PasswordResetExecutionInput,
    PasswordResetMode,
    PasswordResetOptions,
)
from mono365.actions.password_reset_generator import (
    PasswordGeneratorError,
    generate_passwords_for_targets,
    generate_strong_password,
)
from mono365.actions.operations_credentials import execute_reset_password
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_operations import AuthOperationPollResult, AuthOperationStatus
from mono365.graph.errors import GraphNetworkError, GraphErrorDetails
from mono365.graph.models import LiveUser
from mono365.graph.mutation import GraphMutationResult
from mono365.ui.password_reset_dialog import PasswordResetOptionsDialog
from unittest.mock import MagicMock

SENTINEL = "SUPER_SECRET_MUST_NEVER_APPEAR"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 9, 25, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET,
        "display_name": "User",
        "user_principal_name": "user@example.test",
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


def _plan_target(user: LiveUser | None = None) -> ActionPlanTarget:
    return ActionPlanTarget(
        target=_target(user),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="",
        current_state="Cloud-managed account",
        planned_change="Reset password",
    )


def test_strong_generator_length_and_classes() -> None:
    options = PasswordResetOptions(length=16)
    password = generate_strong_password(options)
    assert len(password) == 16
    assert any(c.isupper() for c in password)
    assert any(c.islower() for c in password)
    assert any(c.isdigit() for c in password)
    assert any(c in "!@#$%^&*()-_=+[]{}?" for c in password)


def test_strong_generator_rejects_single_category() -> None:
    options = PasswordResetOptions(
        include_uppercase=True,
        include_lowercase=False,
        include_numbers=False,
        include_symbols=False,
    )
    with pytest.raises(PasswordGeneratorError):
        generate_strong_password(options)


def test_bulk_generates_unique_passwords() -> None:
    options = PasswordResetOptions()
    passwords = generate_passwords_for_targets(options, target_count=3)
    assert len(passwords) == 3
    assert len(set(passwords)) == 3


def test_manual_mode_requires_single_target() -> None:
    options = PasswordResetOptions(mode=PasswordResetMode.MANUAL)
    with pytest.raises(PasswordGeneratorError):
        generate_passwords_for_targets(
            options,
            target_count=2,
            manual_password=SENTINEL,
        )


def test_execution_input_repr_redacts_manual() -> None:
    item = PasswordResetExecutionInput(
        options=PasswordResetOptions(mode=PasswordResetMode.MANUAL),
        manual_password=SENTINEL,
    )
    assert SENTINEL not in repr(item)


def test_synced_user_not_blocked_but_cloud_eligible() -> None:
    assert reset_password_block_reason(
        _user(on_premises_sync_enabled=True),
        operator_object_id=OPERATOR,
        target_object_id=TARGET,
    ) is None
    assert SYNCED_PASSWORD_WRITEBACK_WARNING


def test_reset_posts_supplied_password_body() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="rid",
        payload=None,
        location=f"https://graph.microsoft.com/v1.0/users/{TARGET}/authentication/operations/op1",
    )
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    execute_reset_password(
        _target(),
        mutation,
        auth_ops,
        operation_id="op-1",
        new_password=SENTINEL,
    )
    assert mutation.post.call_args.kwargs["json_body"] == {"newPassword": SENTINEL}


def test_post_network_ambiguity_retains_password_credential() -> None:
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
    assert outcome.credential.secret_value == SENTINEL


def test_lro_failed_discards_password() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="rid",
        payload=None,
        location=f"https://graph.microsoft.com/v1.0/users/{TARGET}/authentication/operations/op1",
    )
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.FAILED,
        "Example failure reason",
    )
    outcome = execute_reset_password(
        _target(),
        mutation,
        auth_ops,
        operation_id="op-1",
        new_password=SENTINEL,
    )
    assert outcome.credential is None
    assert "Example failure reason" in (outcome.result.safe_error or "")


def test_password_reset_dialog_force_change_disabled(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    assert dialog._force_change.isChecked()
    assert not dialog._force_change.isEnabled()
    assert dialog._mode_strong.isChecked()
    assert dialog._length.value() == 14


def test_password_reset_dialog_bulk_disables_manual(qapp) -> None:
    targets = (_plan_target(), _plan_target(_user(id="cccccccc-cccc-4ccc-8ccc-cccccccccccc")))
    dialog = PasswordResetOptionsDialog(targets)
    assert not dialog._mode_manual.isEnabled()
