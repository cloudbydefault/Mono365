"""Credential mutation executors (password reset and TAP)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.actions.plan import (
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget
from mono365.graph.auth_operations import (
    AuthOperationStatus,
    GraphAuthOperations,
    password_reset_path,
    tap_create_path,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphNetworkError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.mutation import GraphMutationClient

_PERMISSION_MESSAGE = (
    "The delegated permission or signed-in administrator role may not permit "
    "this operation for the selected user."
)
_UNCERTAIN_MESSAGE = (
    "Microsoft Graph did not return a definitive result. Verify the target "
    "before retrying."
)
_PASSWORD_DETAIL = "Temporary password generated and shown securely."
_TAP_DETAIL = "Temporary Access Pass created and shown securely."
_UNVERIFIED_RESET_NOTE = (
    "A temporary password was returned, but the final reset status could not "
    "be verified. Treat it as unverified until you confirm sign-in behavior."
)
_PROCESSING_MESSAGE = "Password reset was accepted and is still processing."
_MISSING_GENERATED_PASSWORD_MESSAGE = (
    "Microsoft Graph reported that the reset completed, but the generated "
    "temporary password was not returned. Verify the account before attempting "
    "another reset."
)


@dataclass(frozen=True, slots=True)
class CredentialTargetOutcome:
    result: ActionTargetResult
    credential: EphemeralCredential | None = None


def execute_reset_password(
    target: ActionTarget,
    mutation: GraphMutationClient,
    auth_ops: GraphAuthOperations,
    *,
    operation_id: str,
) -> CredentialTargetOutcome:
    assert target.object_id is not None
    path = password_reset_path(target.object_id)
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.USER_RESET_PASSWORD,
            json_body={},
        )
    except GraphPermissionError:
        return CredentialTargetOutcome(
            _failed(target, _PERMISSION_MESSAGE, None),
        )
    except GraphNetworkError as error:
        return CredentialTargetOutcome(
            _uncertain(
                target,
                error.details.message or _UNCERTAIN_MESSAGE,
                None,
                requested_change="Reset password",
            ),
        )
    except GraphRequestError as error:
        return CredentialTargetOutcome(
            _failed(target, error.details.message, error.details.request_id),
        )

    secret = _extract_password(result.payload)
    credential = _password_credential(target, operation_id, secret) if secret else None

    if not result.location:
        if secret:
            return CredentialTargetOutcome(
                ActionTargetResult(
                    target=target,
                    outcome=TargetOutcome.SUCCEEDED,
                    verification=VerificationState.ACKNOWLEDGED_DELAYED,
                    request_id=result.request_id,
                    pre_state="Cloud-managed account",
                    requested_change="Reset password",
                    safe_error=_PROCESSING_MESSAGE,
                ),
                credential,
            )
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.UNCERTAIN,
                verification=VerificationState.UNCERTAIN,
                request_id=result.request_id,
                pre_state="Cloud-managed account",
                requested_change="Reset password",
                safe_error=_UNCERTAIN_MESSAGE,
            ),
            credential=None,
        )

    poll = auth_ops.poll_until_terminal(
        result.location,
        expected_user_object_id=target.object_id,
        initial_retry_after=result.retry_after,
    )

    if poll.status is AuthOperationStatus.FAILED:
        return CredentialTargetOutcome(
            _failed(
                target,
                poll.safe_error or "Password reset failed.",
                result.request_id,
            ),
            credential=None,
        )

    if poll.status is AuthOperationStatus.SUCCEEDED:
        if credential is None:
            return CredentialTargetOutcome(
                ActionTargetResult(
                    target=target,
                    outcome=TargetOutcome.UNCERTAIN,
                    verification=VerificationState.UNCERTAIN,
                    request_id=result.request_id,
                    pre_state="Cloud-managed account",
                    requested_change="Reset password",
                    safe_error=_MISSING_GENERATED_PASSWORD_MESSAGE,
                ),
                credential=None,
            )
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=result.request_id,
                pre_state="Cloud-managed account",
                requested_change="Reset password",
                safe_error=_PASSWORD_DETAIL,
            ),
            credential,
        )

    if poll.status is AuthOperationStatus.RUNNING:
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
                request_id=result.request_id,
                pre_state="Cloud-managed account",
                requested_change="Reset password",
                safe_error=poll.safe_error or _PROCESSING_MESSAGE,
            ),
            credential,
        )

    if poll.status is AuthOperationStatus.UNKNOWN:
        unverified = credential
        if unverified is not None:
            unverified = EphemeralCredential(
                operation_id=unverified.operation_id,
                target_object_id=unverified.target_object_id,
                target_upn=unverified.target_upn,
                target_display_name=unverified.target_display_name,
                kind=unverified.kind,
                secret_value=unverified.secret_value,
                status_note=_UNVERIFIED_RESET_NOTE,
            )
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.UNCERTAIN,
                verification=VerificationState.UNCERTAIN,
                request_id=result.request_id,
                pre_state="Cloud-managed account",
                requested_change="Reset password",
                safe_error=poll.safe_error or _UNVERIFIED_RESET_NOTE,
            ),
            unverified,
        )

    return CredentialTargetOutcome(
        _failed(target, "Password reset returned an unexpected status.", result.request_id),
        credential=None,
    )


def execute_create_tap(
    target: ActionTarget,
    mutation: GraphMutationClient,
    *,
    operation_id: str,
) -> CredentialTargetOutcome:
    assert target.object_id is not None
    path = tap_create_path(target.object_id)
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.USER_TAP_READWRITE,
            json_body={},
        )
    except GraphPermissionError:
        return CredentialTargetOutcome(_failed(target, _PERMISSION_MESSAGE, None))
    except GraphNetworkError as error:
        return CredentialTargetOutcome(
            _uncertain(
                target,
                error.details.message or _UNCERTAIN_MESSAGE,
                None,
                requested_change="Create Temporary Access Pass",
            ),
        )
    except GraphRequestError as error:
        return CredentialTargetOutcome(
            _failed(target, error.details.message, error.details.request_id),
        )

    secret = _extract_tap(result.payload)
    if secret is None:
        return CredentialTargetOutcome(
            _failed(target, "Temporary Access Pass was not returned by Microsoft Graph.", result.request_id),
        )
    credential = EphemeralCredential(
        operation_id=operation_id,
        target_object_id=target.object_id,
        target_upn=target.user_principal_name,
        target_display_name=target.display_name,
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=secret,
        lifetime_minutes=_int_field(result.payload, "lifetimeInMinutes"),
        is_usable_once=_bool_field(result.payload, "isUsableOnce"),
        starts_at=_datetime_field(result.payload, "startDateTime"),
        status_note="Created in Microsoft 365",
    )
    return CredentialTargetOutcome(
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=result.request_id,
            pre_state="Authentication credential state not modified yet",
            requested_change="Create Temporary Access Pass",
            safe_error=_TAP_DETAIL,
        ),
        credential,
    )


def _password_credential(
    target: ActionTarget,
    operation_id: str,
    secret: str,
) -> EphemeralCredential:
    assert target.object_id is not None
    return EphemeralCredential(
        operation_id=operation_id,
        target_object_id=target.object_id,
        target_upn=target.user_principal_name,
        target_display_name=target.display_name,
        kind=EphemeralCredentialKind.PASSWORD,
        secret_value=secret,
        status_note="Generated by Microsoft 365",
    )


def _extract_password(payload: dict[str, object] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("newPassword")
    return value if isinstance(value, str) and value else None


def _extract_tap(payload: dict[str, object] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("temporaryAccessPass")
    return value if isinstance(value, str) and value else None


def _int_field(payload: dict[str, object] | None, key: str) -> int | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get(key)
    return value if isinstance(value, int) else None


def _bool_field(payload: dict[str, object] | None, key: str) -> bool | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get(key)
    return value if isinstance(value, bool) else None


def _datetime_field(payload: dict[str, object] | None, key: str) -> datetime | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
    )


def _uncertain(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    requested_change: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error=message or _UNCERTAIN_MESSAGE,
        request_id=request_id,
        requested_change=requested_change,
    )
