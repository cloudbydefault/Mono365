"""Execute optional distribution list delegate membership with verification."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.distribution_group_delegation import (
    MEMBERSHIP_ALREADY_MEMBER_LABEL,
    DistributionGroupMembershipMutation,
    dl_membership_step_label,
)
from mono365.actions.offboarding_poll import poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    SESSION_CHANGED_AFTER_MUTATION,
    SESSION_CHANGED_BEFORE_MUTATION,
    FrozenExchangeSessionChanged,
    require_frozen_exchange_session,
)
from mono365.actions.targets import ActionTarget
from mono365.exchange.discovery import (
    fetch_distribution_group,
    fetch_distribution_group_members,
    member_list_contains_user,
)
from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.group_validation import validate_dl_group_membership_mutation
from mono365.exchange.mutation import add_distribution_group_member
from mono365.exchange.session import ExchangeSessionService

_UNCERTAIN_MESSAGE = (
    "Exchange Online did not return a definitive result. Verify the target "
    "before retrying."
)
_UNVERIFIED_MESSAGE = (
    "Exchange accepted the command, but Mono365 could not verify that the "
    "delegate was added as a group member."
)


@dataclass(frozen=True, slots=True)
class MembershipMutationExecution:
    result: ActionTargetResult
    systemic_stop: bool = False


def execute_distribution_group_membership_mutation(
    target: ActionTarget,
    mutation: DistributionGroupMembershipMutation,
    exchange: ExchangeSessionService,
    *,
    frozen_tenant_id: str,
    frozen_exchange_epoch: int,
    sleep,
    clock=None,
) -> MembershipMutationExecution:
    label = dl_membership_step_label()
    pre_state = "Not a group member"
    if exchange.lifecycle_epoch != frozen_exchange_epoch:
        return MembershipMutationExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_BEFORE_MUTATION),
            systemic_stop=True,
        )
    if not exchange.verify_connection_active():
        return MembershipMutationExecution(
            _blocked(target, label, pre_state, "Exchange Online is not connected."),
            systemic_stop=True,
        )
    if not exchange.ensure_connected_for_tenant(frozen_tenant_id):
        return MembershipMutationExecution(
            _blocked(
                target,
                label,
                pre_state,
                "Exchange Online tenant binding no longer matches this workflow.",
            ),
            systemic_stop=True,
        )
    worker = exchange.worker_client()
    try:
        group_snapshot = fetch_distribution_group(
            worker, mutation.group.exchange_identity
        )
    except ExchangeError as error:
        return MembershipMutationExecution(_failed(target, label, pre_state, error.message))
    block_reason = validate_dl_group_membership_mutation(
        group_snapshot,
        frozen_external_directory_object_id=mutation.group.external_directory_object_id,
    )
    if block_reason:
        return MembershipMutationExecution(
            _blocked(target, label, pre_state, block_reason)
        )
    member_identity = (
        mutation.delegate.primary_smtp_address
        or mutation.delegate.user_principal_name
        or mutation.delegate.exchange_identity
    )
    if not member_identity:
        return MembershipMutationExecution(
            _blocked(
                target,
                label,
                pre_state,
                "Delegate does not have a usable Exchange recipient identity.",
            )
        )
    try:
        members = fetch_distribution_group_members(worker, group_snapshot.identity)
    except ExchangeError as error:
        return MembershipMutationExecution(_failed(target, label, pre_state, error.message))
    if member_list_contains_user(
        members,
        user_object_id=mutation.delegate.object_id,
        user_mail=member_identity,
    ):
        return MembershipMutationExecution(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change=MEMBERSHIP_ALREADY_MEMBER_LABEL,
                pre_state="Already a group member",
                step_label=MEMBERSHIP_ALREADY_MEMBER_LABEL,
            )
        )
    try:
        require_frozen_exchange_session(exchange, frozen_exchange_epoch)
        add_distribution_group_member(
            worker,
            group_identity=group_snapshot.identity,
            member_identity=member_identity,
        )
    except FrozenExchangeSessionChanged:
        return MembershipMutationExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_BEFORE_MUTATION),
            systemic_stop=True,
        )
    except ExchangePermissionError as error:
        return MembershipMutationExecution(
            _failed(target, label, pre_state, error.message)
        )
    except ExchangeError as error:
        if error.ambiguity:
            verified = _verify_after_ambiguity(
                target,
                exchange,
                group_snapshot.identity,
                mutation.delegate.object_id,
                member_identity,
                label,
                pre_state,
                error.message,
                frozen_exchange_epoch=frozen_exchange_epoch,
            )
            return MembershipMutationExecution(verified, systemic_stop=True)
        return MembershipMutationExecution(
            _failed(target, label, pre_state, error.message)
        )
    return _verify_added(
        target,
        mutation,
        exchange,
        group_snapshot.identity,
        member_identity,
        label,
        pre_state,
        sleep,
        frozen_exchange_epoch=frozen_exchange_epoch,
    )


def _verify_added(
    target: ActionTarget,
    mutation: DistributionGroupMembershipMutation,
    exchange: ExchangeSessionService,
    group_identity: str,
    member_identity: str,
    label: str,
    pre_state: str,
    sleep,
    *,
    frozen_exchange_epoch: int,
) -> MembershipMutationExecution:
    worker = exchange.worker_client()

    def read_present() -> bool | None:
        try:
            require_frozen_exchange_session(exchange, frozen_exchange_epoch)
            members = fetch_distribution_group_members(worker, group_identity)
        except FrozenExchangeSessionChanged:
            return None
        except ExchangeError:
            return None
        return member_list_contains_user(
            members,
            user_object_id=mutation.delegate.object_id,
            user_mail=member_identity,
        )

    last_state: bool | None = None

    def present_predicate() -> bool:
        nonlocal last_state
        last_state = read_present()
        return last_state is True

    if poll_until(present_predicate, timeout_s=25.0, interval_s=2.0, sleep=sleep):
        return MembershipMutationExecution(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change=label,
                pre_state=pre_state,
                step_label=label,
            )
        )
    try:
        require_frozen_exchange_session(exchange, frozen_exchange_epoch)
    except FrozenExchangeSessionChanged:
        return MembershipMutationExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_AFTER_MUTATION),
            systemic_stop=True,
        )
    if last_state is False:
        return MembershipMutationExecution(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.VERIFICATION_FAILED,
                requested_change=label,
                pre_state=pre_state,
                safe_error=_UNVERIFIED_MESSAGE,
                step_label=label,
            )
        )
    return MembershipMutationExecution(
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            requested_change=label,
            pre_state=pre_state,
            safe_error=_UNCERTAIN_MESSAGE,
            step_label=label,
        )
    )


def _verify_after_ambiguity(
    target: ActionTarget,
    exchange: ExchangeSessionService,
    group_identity: str,
    user_object_id: str,
    member_identity: str,
    label: str,
    pre_state: str,
    message: str,
    *,
    frozen_exchange_epoch: int,
) -> ActionTargetResult:
    worker = exchange.worker_client()

    def read_present() -> bool | None:
        try:
            require_frozen_exchange_session(exchange, frozen_exchange_epoch)
            members = fetch_distribution_group_members(worker, group_identity)
        except (FrozenExchangeSessionChanged, ExchangeError):
            return None
        return member_list_contains_user(
            members,
            user_object_id=user_object_id,
            user_mail=member_identity,
        )

    if read_present() is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=label,
            pre_state=pre_state,
            step_label=label,
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        requested_change=label,
        pre_state=pre_state,
        safe_error=message or _UNCERTAIN_MESSAGE,
        step_label=label,
    )


def _blocked(
    target: ActionTarget,
    label: str,
    pre_state: str,
    message: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=label,
        pre_state=pre_state,
        safe_error=message,
        step_label=label,
    )


def _failed(
    target: ActionTarget,
    label: str,
    pre_state: str,
    message: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=label,
        pre_state=pre_state,
        safe_error=message,
        step_label=label,
    )