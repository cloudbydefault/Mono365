"""Credential mutation executors (password reset and TAP)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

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
    "password reset for this user."
)
_UNCERTAIN_MESSAGE = (
    "Microsoft Graph did not return a definitive result. Verify the target "
    "before retrying."
)
_PASSWORD_DETAIL = "Temporary password generated and shown securely."
_TAP_DETAIL = "Temporary Access Pass created and shown securely."
_UNVERIFIED_RESET_NOTE = (
    "Reset outcome could not be verified. This may be the user's new password. "
    "Do not retry blindly."
)
_PROCESSING_MESSAGE = "Password reset was accepted and is still processing."
_VERIFIED_STATUS_NOTE = "Verified · Change required at next sign-in"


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
    new_password: str,
) -> CredentialTargetOutcome:
    assert target.object_id is not None
    path = password_reset_path(target.object_id)
    pre_state = _pre_state(target)
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.USER_RESET_PASSWORD,
            json_body={"newPassword": new_password},
        )
    except GraphPermissionError:
        return CredentialTargetOutcome(
            _failed(target, _PERMISSION_MESSAGE, None, pre_state=pre_state),
        )
    except GraphNetworkError as error:
        return _uncertain_with_password(
            target,
            error.details.message or _UNCERTAIN_MESSAGE,
            None,
            operation_id=operation_id,
            new_password=new_password,
            pre_state=pre_state,
        )
    except GraphRequestError as error:
        return CredentialTargetOutcome(
            _failed(target, error.details.message, error.details.request_id, pre_state=pre_state),
        )

    credential = _password_credential(
        target,
        operation_id,
        new_password,
        status_note=_VERIFIED_STATUS_NOTE,
    )

    if not result.location:
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
                request_id=result.request_id,
                pre_state=pre_state,
                requested_change="Reset password",
                safe_error=_PROCESSING_MESSAGE,
            ),
            credential,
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
                pre_state=pre_state,
            ),
            credential=None,
        )

    if poll.status is AuthOperationStatus.SUCCEEDED:
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=result.request_id,
                pre_state=pre_state,
                requested_change="Reset password",
                safe_error=_PASSWORD_DETAIL,
            ),
            credential,
        )

    if poll.status is AuthOperationStatus.RUNNING:
        delayed = EphemeralCredential(
            operation_id=credential.operation_id,
            target_object_id=credential.target_object_id,
            target_upn=credential.target_upn,
            target_display_name=credential.target_display_name,
            kind=credential.kind,
            secret_value=credential.secret_value,
            status_note="Accepted — reset is still processing",
        )
        return CredentialTargetOutcome(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
                request_id=result.request_id,
                pre_state=pre_state,
                requested_change="Reset password",
                safe_error=poll.safe_error or _PROCESSING_MESSAGE,
            ),
            delayed,
        )

    if poll.status is AuthOperationStatus.UNKNOWN:
        return _uncertain_with_password(
            target,
            poll.safe_error or _UNVERIFIED_RESET_NOTE,
            result.request_id,
            operation_id=operation_id,
            new_password=new_password,
            pre_state=pre_state,
        )

    return CredentialTargetOutcome(
        _failed(
            target,
            "Password reset returned an unexpected status.",
            result.request_id,
            pre_state=pre_state,
        ),
        credential=None,
    )


def execute_create_tap(
    target: ActionTarget,
    mutation: GraphMutationClient,
    *,
    operation_id: str,
    lifetime_minutes: int | None = None,
    is_usable_once: bool | None = None,
) -> CredentialTargetOutcome:
    assert target.object_id is not None
    path = tap_create_path(target.object_id)
    json_body: dict[str, object] = {}
    if lifetime_minutes is not None:
        json_body["lifetimeInMinutes"] = lifetime_minutes
    if is_usable_once is not None:
        json_body["isUsableOnce"] = is_usable_once
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.USER_TAP_READWRITE,
            json_body=json_body,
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
    lifetime_minutes = _int_field(result.payload, "lifetimeInMinutes")
    starts_at = _graph_utc_datetime(result.payload, "startDateTime")
    created_at = _graph_utc_datetime(result.payload, "createdDateTime") or starts_at
    method_id = _text_field(result.payload, "id")
    expires_at = _compute_tap_expires_at(
        result.payload,
        starts_at=starts_at,
        lifetime_minutes=lifetime_minutes,
    )
    credential = EphemeralCredential(
        operation_id=operation_id,
        target_object_id=target.object_id,
        target_upn=target.user_principal_name,
        target_display_name=target.display_name,
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=secret,
        lifetime_minutes=lifetime_minutes,
        is_usable_once=_bool_field(result.payload, "isUsableOnce"),
        starts_at=starts_at,
        expires_at=expires_at,
        status_note="Created in Microsoft 365",
        authentication_method_id=method_id,
        method_created_at=created_at,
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


def _pre_state(target: ActionTarget) -> str:
    from mono365.actions.credential_policy import password_current_state

    return password_current_state(target.live_user)


def _password_credential(
    target: ActionTarget,
    operation_id: str,
    secret: str,
    *,
    status_note: str,
) -> EphemeralCredential:
    assert target.object_id is not None
    return EphemeralCredential(
        operation_id=operation_id,
        target_object_id=target.object_id,
        target_upn=target.user_principal_name,
        target_display_name=target.display_name,
        kind=EphemeralCredentialKind.PASSWORD,
        secret_value=secret,
        status_note=status_note,
    )


def _uncertain_with_password(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    operation_id: str,
    new_password: str,
    pre_state: str,
) -> CredentialTargetOutcome:
    credential = _password_credential(
        target,
        operation_id,
        new_password,
        status_note=_UNVERIFIED_RESET_NOTE,
    )
    return CredentialTargetOutcome(
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            safe_error=message or _UNVERIFIED_RESET_NOTE,
            request_id=request_id,
            pre_state=pre_state,
            requested_change="Reset password",
        ),
        credential,
    )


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


def _text_field(payload: dict[str, object] | None, key: str) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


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


def _graph_utc_datetime(payload: dict[str, object] | None, key: str) -> datetime | None:
    parsed = _datetime_field(payload, key)
    if parsed is None or parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _compute_tap_expires_at(
    payload: dict[str, object] | None,
    *,
    starts_at: datetime | None,
    lifetime_minutes: int | None,
) -> datetime | None:
    if lifetime_minutes is None or lifetime_minutes <= 0:
        return None
    anchor = starts_at
    if anchor is None:
        anchor = _graph_utc_datetime(payload, "createdDateTime")
    if anchor is None:
        return None
    return anchor + timedelta(minutes=lifetime_minutes)


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    pre_state: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
        pre_state=pre_state,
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
