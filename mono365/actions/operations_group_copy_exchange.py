"""Exchange Online group membership add for group copy."""

from __future__ import annotations

from mono365.actions.group_membership_copy import GroupMembershipCopyItem, requested_change_label
from mono365.actions.offboarding_poll import poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.exchange.discovery import (
    fetch_distribution_group,
    fetch_distribution_group_members,
    member_list_contains_user,
)
from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.group_validation import validate_exchange_group_for_membership_change
from mono365.exchange.mutation import add_distribution_group_member
from mono365.exchange.session import ExchangeSessionService

_UNCERTAIN_MESSAGE = (
    "Exchange Online did not return a definitive result. Verify the target "
    "before retrying."
)


def execute_add_exchange_group_membership(
    target: ActionTarget,
    item: GroupMembershipCopyItem,
    exchange: ExchangeSessionService,
    *,
    frozen_tenant_id: str,
    source_object_id: str,
    source_upn: str | None,
    target_upn: str | None,
) -> ActionTargetResult:
    label = requested_change_label(item)
    if not target_upn:
        return _blocked(
            target,
            label,
            "Target user does not have a usable Exchange recipient identity.",
        )
    if not exchange.verify_connection_active():
        return _blocked(target, label, "Exchange Online is not connected.")
    if not exchange.ensure_connected_for_tenant(frozen_tenant_id):
        return _blocked(
            target,
            label,
            "Exchange Online tenant binding no longer matches this workflow.",
        )
    worker = exchange.worker_client()
    identity = item.exchange_primary_smtp or item.display_name
    try:
        group_snapshot = fetch_distribution_group(worker, identity)
    except ExchangeError as error:
        return _blocked(target, label, error.message)
    block_reason = validate_exchange_group_for_membership_change(
        group_snapshot,
        frozen_graph_group_id=item.group_id,
        frozen_exchange_kind=item.exchange_group_kind,
    )
    if block_reason:
        return _blocked(target, label, block_reason)
    try:
        members = fetch_distribution_group_members(worker, group_snapshot.identity)
    except ExchangeError as error:
        return _blocked(target, label, error.message)
    if not member_list_contains_user(
        members,
        user_object_id=source_object_id,
        user_mail=source_upn,
    ):
        return _blocked(
            target,
            label,
            "Source user is no longer a direct member of this Exchange group.",
        )
    if member_list_contains_user(
        members,
        user_object_id=target.object_id or "",
        user_mail=target_upn,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
            pre_state="Direct membership already present",
        )
    try:
        add_distribution_group_member(
            worker,
            group_identity=group_snapshot.identity,
            member_identity=target_upn,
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
                target.object_id or "",
                target_upn,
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
    return _verify_added(
        target,
        exchange,
        group_snapshot.identity,
        target.object_id or "",
        target_upn,
        label,
    )


def _verify_added(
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

    def read_present() -> bool | None:
        try:
            members = fetch_distribution_group_members(worker, group_identity)
        except ExchangeError:
            return None
        if member_list_contains_user(
            members,
            user_object_id=user_object_id,
            user_mail=user_upn,
        ):
            return True
        return False

    last_state: bool | None = None

    def present_predicate() -> bool:
        nonlocal last_state
        last_state = read_present()
        return last_state is True

    if poll_until(present_predicate, timeout_s=25.0, interval_s=2.0):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=label,
            pre_state="Missing direct membership",
        )
    if last_state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFICATION_FAILED,
            safe_error="Exchange group membership was not observed after the add.",
            requested_change=label,
            pre_state="Missing direct membership",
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
    if member_list_contains_user(
        members,
        user_object_id=user_object_id,
        user_mail=user_upn,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=label,
            pre_state="Missing direct membership",
        )
    return _uncertain(target, label, message)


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
