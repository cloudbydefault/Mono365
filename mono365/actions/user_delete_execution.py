"""Execution-time live validation before recoverable user DELETE."""

from __future__ import annotations

from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.actions.user_delete_policy import (
    assess_user_delete_protection,
    eligibility_for_delete_block,
)
from mono365.graph.client import GraphClient
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphRequestError
from mono365.graph.models import LiveUser
from mono365.graph.users import GraphUsers

_IDENTITY_DRIFT_MESSAGE = (
    "The confirmed user identity changed in Microsoft Graph (for example UPN). "
    "Return to preview and confirm again before deleting."
)
_OBJECT_ID_DRIFT_MESSAGE = (
    "Live object ID no longer matches the confirmed target. "
    "Return to preview and confirm again before deleting."
)
_INCOMPLETE_IDENTITY_MESSAGE = (
    "Confirmed user identity is incomplete (UPN missing). "
    "Return to preview and confirm again before deleting."
)


def prepare_delete_user_for_execution(
    confirmed: ActionTarget,
    *,
    users: GraphUsers,
    client: GraphClient,
    operator_object_id: str | None,
    granted_capabilities: frozenset[GraphCapability],
    requested_change: str = "Delete user (recoverable)",
) -> ActionTarget | ActionTargetResult:
    """Fetch live state, verify frozen identity, then run deletion protection."""

    if confirmed.object_id is None:
        return _blocked(
            confirmed,
            "Target object ID is missing.",
            requested_change=requested_change,
        )

    try:
        live = users.get(confirmed.object_id)
    except GraphNotFoundError:
        return ActionTargetResult(
            target=confirmed,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error="User is no longer present in the active directory.",
            requested_change=requested_change,
        )
    except GraphNetworkError as error:
        return ActionTargetResult(
            target=confirmed,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=error.details.message,
            requested_change=requested_change,
        )
    except GraphRequestError as error:
        return ActionTargetResult(
            target=confirmed,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=error.details.message,
            request_id=error.details.request_id,
            requested_change=requested_change,
        )

    drift = _identity_drift_message(confirmed, live)
    if drift is not None:
        return _blocked(confirmed, drift, requested_change=requested_change)

    assessment = assess_user_delete_protection(
        client,
        live,
        operator_object_id=operator_object_id,
        target_object_id=live.id,
        granted_capabilities=granted_capabilities,
    )
    if not assessment.allows_delete:
        return _blocked(
            confirmed,
            assessment.block_reason or "Deletion blocked by protection policy.",
            requested_change=requested_change,
        )

    return ActionTarget(
        target_type=confirmed.target_type,
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        origin=confirmed.origin,
        snapshot_target=confirmed.snapshot_target,
        live_user=live,
        input_token=confirmed.input_token,
    )


def _identity_drift_message(confirmed: ActionTarget, live: LiveUser) -> str | None:
    if live.id.casefold() != confirmed.object_id.casefold():
        return _OBJECT_ID_DRIFT_MESSAGE
    confirmed_upn = _normalize_upn(confirmed.user_principal_name)
    live_upn = _normalize_upn(live.user_principal_name)
    if confirmed_upn is None or live_upn is None:
        return _INCOMPLETE_IDENTITY_MESSAGE
    if confirmed_upn != live_upn:
        return _IDENTITY_DRIFT_MESSAGE
    return None


def _normalize_upn(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed or trimmed == "—":
        return None
    return trimmed.casefold()


def _blocked(
    target: ActionTarget,
    message: str,
    *,
    requested_change: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        requested_change=requested_change,
    )


__all__ = ["prepare_delete_user_for_execution"]
