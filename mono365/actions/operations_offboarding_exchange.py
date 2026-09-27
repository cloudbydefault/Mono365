"""Exchange Online group membership removal for offboarding."""

from __future__ import annotations

from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.actions.offboarding_poll import poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.exchange.discovery import (
    fetch_distribution_group,
    fetch_distribution_group_members,
    member_list_contains_user,
)
from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.group_validation import validate_exchange_group_for_removal
from mono365.exchange.mutation import remove_distribution_group_member
from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.worker import ExchangeWorkerClient

_UNCERTAIN_MESSAGE = (
    "Microsoft Graph did not return a definitive result. Verify the target "
    "before retrying."
)


def execute_remove_exchange_group_membership(
    target: ActionTarget,
    exchange: ExchangeSessionService,
    *,
    frozen_graph_group_id: str,
    group_display_name: str,
    exchange_identity: str | None,
    primary_smtp: str | None,
    exchange_group_kind: ExchangeGroupKind,
    frozen_tenant_id: str | None,
    user_object_id: str,
    user_upn: str | None,
) -> ActionTargetResult:
    label = _requested_label(group_display_name, exchange_group_kind)
    if not exchange.verify_connection_active():
        return _blocked(target, label, "Exchange Online is not connected.")
    if frozen_tenant_id and not exchange.ensure_connected_for_tenant(frozen_tenant_id):
        return _blocked(
            target,
            label,
            "Exchange Online tenant binding no longer matches this workflow.",
        )
    worker = exchange.worker_client()
    identity = exchange_identity or primary_smtp or group_display_name
    try:
        group_snapshot = fetch_distribution_group(worker, identity)
    except ExchangeError as error:
        return _uncertain(target, label, error.message)
    block_reason = validate_exchange_group_for_removal(
        group_snapshot,
        frozen_graph_group_id=frozen_graph_group_id,
        frozen_exchange_kind=exchange_group_kind,
    )
    if block_reason:
        return _blocked(target, label, block_reason)
    try:
        members = fetch_distribution_group_members(worker, group_snapshot.identity)
    except ExchangeError as error:
        return _uncertain(target, label, error.message)
    if not member_list_contains_user(
        members,
        user_object_id=user_object_id,
        user_mail=user_upn,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    member_identity = user_upn or user_object_id
    try:
        remove_distribution_group_member(
            worker,
            group_identity=group_snapshot.identity,
            member_identity=member_identity,
        )
    except ExchangePermissionError as error:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=error.message,
            requested_change=label,
        )
    except ExchangeError as error:
        if error.ambiguity:
            return _verify_after_ambiguity(
                target,
                exchange,
                group_snapshot.identity,
                user_object_id,
                user_upn,
                label,
                error.message,
            )
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=error.message,
            requested_change=label,
        )
    return _verify_removed(
        target,
        exchange,
        group_snapshot.identity,
        user_object_id,
        user_upn,
        label,
    )


def _verify_removed(
    target: ActionTarget,
    exchange: ExchangeSessionService,
    group_identity: str,
    user_object_id: str,
    user_upn: str | None,
    label: str,
) -> ActionTargetResult:
    if not exchange.verify_connection_active():
        return _uncertain(target, label, _UNCERTAIN_MESSAGE)
    worker = exchange.worker_client()

    def read_absent() -> bool | None:
        try:
            members = fetch_distribution_group_members(worker, group_identity)
        except ExchangeError:
            return None
        if member_list_contains_user(
            members,
            user_object_id=user_object_id,
            user_mail=user_upn,
        ):
            return False
        return True

    last_state: bool | None = None

    def absent_predicate() -> bool:
        nonlocal last_state
        last_state = read_absent()
        return last_state is True

    if poll_until(absent_predicate, timeout_s=25.0, interval_s=2.0):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=label,
        )
    if last_state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFICATION_FAILED,
            safe_error="Exchange group membership is still present after removal.",
            requested_change=label,
        )
    return _uncertain(target, label, _UNCERTAIN_MESSAGE)


def _verify_after_ambiguity(
    target: ActionTarget,
    exchange: ExchangeSessionService,
    group_identity: str,
    user_object_id: str,
    user_upn: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    if not exchange.verify_connection_active():
        return _uncertain(target, label, message)
    worker = exchange.worker_client()
    try:
        members = fetch_distribution_group_members(worker, group_identity)
    except ExchangeError:
        return _uncertain(target, label, message)
    if not member_list_contains_user(
        members,
        user_object_id=user_object_id,
        user_mail=user_upn,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=label,
        )
    return _uncertain(target, label, message)


def _requested_label(display_name: str, kind: ExchangeGroupKind) -> str:
    if kind is ExchangeGroupKind.MAIL_ENABLED_SECURITY:
        return f"Remove mail-enabled security group: {display_name}"
    return f"Remove distribution group: {display_name}"


def _blocked(target: ActionTarget, label: str, message: str) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        requested_change=label,
    )


def _uncertain(
    target: ActionTarget,
    label: str,
    message: str | None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error=message or _UNCERTAIN_MESSAGE,
        requested_change=label,
    )
