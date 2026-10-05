"""Execute one Distribution List membership add with verified readback."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.distribution_list_membership import (
    ADD_STEP_LABEL,
    ALREADY_MEMBER_LABEL,
    DIR_SYNCED_BLOCK_MESSAGE,
    DistributionListMembershipMutation,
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
    "user was added as a group member."
)
_DIR_SYNC_SNIPPET = "directory-synchronized"


@dataclass(frozen=True, slots=True)
class MembershipAddExecution:
    result: ActionTargetResult
    systemic_stop: bool = False


def execute_distribution_list_membership_add(
    target: ActionTarget,
    mutation: DistributionListMembershipMutation,
    exchange: ExchangeSessionService,
    *,
    frozen_tenant_id: str,
    frozen_exchange_epoch: int,
    sleep,
    clock=None,
) -> MembershipAddExecution:
    label = ADD_STEP_LABEL
    pre_state = "Not a member"
    if exchange.lifecycle_epoch != frozen_exchange_epoch:
        return MembershipAddExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_BEFORE_MUTATION),
            systemic_stop=True,
        )
    if not exchange.verify_connection_active():
        return MembershipAddExecution(
            _blocked(target, label, pre_state, "Exchange Online is not connected."),
            systemic_stop=True,
        )
    if not exchange.ensure_connected_for_tenant(frozen_tenant_id):
        return MembershipAddExecution(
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
        return MembershipAddExecution(_failed(target, label, pre_state, error.message))
    block_reason = validate_dl_group_membership_mutation(
        group_snapshot,
        frozen_external_directory_object_id=mutation.group.external_directory_object_id,
    )
    if block_reason:
        message = (
            DIR_SYNCED_BLOCK_MESSAGE
            if _DIR_SYNC_SNIPPET in block_reason.casefold()
            else block_reason
        )
        return MembershipAddExecution(_blocked(target, label, pre_state, message))
    member_identity = (
        mutation.user.primary_smtp_address
        or mutation.user.user_principal_name
        or mutation.user.exchange_identity
    )
    if not member_identity:
        return MembershipAddExecution(
            _blocked(
                target,
                label,
                pre_state,
                "User does not have a usable Exchange recipient identity.",
            )
        )
    try:
        members = fetch_distribution_group_members(worker, group_snapshot.identity)
    except ExchangeError as error:
        return MembershipAddExecution(_failed(target, label, pre_state, error.message))
    if member_list_contains_user(
        members,
        user_object_id=mutation.user.object_id,
        user_mail=member_identity,
    ):
        return MembershipAddExecution(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change=ALREADY_MEMBER_LABEL,
                pre_state="Already a member",
                step_label=ALREADY_MEMBER_LABEL,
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
        return MembershipAddExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_BEFORE_MUTATION),
            systemic_stop=True,
        )
    except ExchangePermissionError as error:
        return MembershipAddExecution(_failed(target, label, pre_state, error.message))
    except ExchangeError as error:
        if error.ambiguity:
            verified = _verify_after_ambiguity(
                target,
                exchange,
                group_snapshot.identity,
                mutation.user.object_id,
                member_identity,
                label,
                pre_state,
                error.message,
                frozen_exchange_epoch=frozen_exchange_epoch,
            )
            return MembershipAddExecution(verified, systemic_stop=True)
        return MembershipAddExecution(_failed(target, label, pre_state, error.message))
    return _verify_added(
        target,
        mutation,
        exchange,
        group_snapshot.identity,
        member_identity,
        label,
        pre_state,
        sleep,
        clock,
        frozen_exchange_epoch=frozen_exchange_epoch,
    )


def _verify_added(
    target: ActionTarget,
    mutation: DistributionListMembershipMutation,
    exchange: ExchangeSessionService,
    group_identity: str,
    member_identity: str,
    label: str,
    pre_state: str,
    sleep,
    clock,
    *,
    frozen_exchange_epoch: int,
) -> MembershipAddExecution:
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
            user_object_id=mutation.user.object_id,
            user_mail=member_identity,
        )

    last_state: bool | None = None

    def present_predicate() -> bool:
        nonlocal last_state
        last_state = read_present()
        return last_state is True

    poll_kwargs: dict = {"timeout_s": 25.0, "interval_s": 2.0, "sleep": sleep}
    if clock is not None:
        poll_kwargs["clock"] = clock
    if poll_until(present_predicate, **poll_kwargs):
        return MembershipAddExecution(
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
        return MembershipAddExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_AFTER_MUTATION),
            systemic_stop=True,
        )
    if last_state is False:
        return MembershipAddExecution(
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
    return MembershipAddExecution(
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
