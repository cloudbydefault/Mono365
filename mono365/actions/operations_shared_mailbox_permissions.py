"""Execute one shared mailbox permission mutation with verification."""

from __future__ import annotations

from dataclasses import dataclass
import time

from mono365.actions.offboarding_poll import poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    EXCHANGE_PERMISSION_VERIFY_INTERVAL_SECONDS,
    EXCHANGE_PERMISSION_VERIFY_TIMEOUT_SECONDS,
    SESSION_CHANGED_AFTER_MUTATION,
    SESSION_CHANGED_BEFORE_MUTATION,
    ExchangePermissionKind,
    ExchangePermissionOperation,
    FrozenExchangeSessionChanged,
    SharedMailboxDelegationMutation,
    mutation_step_label,
    permission_label,
    require_frozen_exchange_session,
)
from mono365.actions.targets import ActionTarget
from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.permission_mutation import (
    grant_mailbox_full_access,
    grant_mailbox_send_on_behalf,
    grant_recipient_send_as,
    remove_mailbox_full_access,
    remove_mailbox_send_on_behalf,
    remove_recipient_send_as,
)
from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.shared_mailbox_permissions import (
    fetch_mailbox_full_access_delegates,
    fetch_mailbox_send_on_behalf_delegates,
    fetch_recipient_send_as_trustees,
    permission_list_contains_delegate,
)

_UNCERTAIN_MESSAGE = (
    "Exchange Online did not return a definitive permission state. "
    "Verify the target before retrying."
)
_DELAYED_MESSAGE = (
    "Exchange accepted the change, but the updated permission is not visible yet."
)


@dataclass(frozen=True, slots=True)
class PermissionMutationExecution:
    result: ActionTargetResult
    systemic_stop: bool = False


def execute_shared_mailbox_permission_mutation(
    target: ActionTarget,
    mutation: SharedMailboxDelegationMutation,
    exchange: ExchangeSessionService,
    *,
    frozen_tenant_id: str,
    frozen_exchange_epoch: int,
    sleep,
    clock=None,
) -> PermissionMutationExecution:
    label = mutation_step_label(mutation)
    pre_state = _pre_state_label(mutation)
    if exchange.lifecycle_epoch != frozen_exchange_epoch:
        return PermissionMutationExecution(
            _blocked(target, label, pre_state, SESSION_CHANGED_BEFORE_MUTATION),
            systemic_stop=True,
        )
    if not exchange.verify_connection_active():
        return PermissionMutationExecution(
            _blocked(target, label, pre_state, "Exchange Online is not connected."),
            systemic_stop=True,
        )
    if not exchange.ensure_connected_for_tenant(frozen_tenant_id):
        return PermissionMutationExecution(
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
        _run_mutation(worker, mutation)
    except ExchangePermissionError as error:
        return PermissionMutationExecution(
            _failed(target, label, pre_state, error.message)
        )
    except ExchangeError as error:
        if error.ambiguity:
            verified = _verify_after_ambiguity(
                target,
                mutation,
                exchange,
                label,
                pre_state,
                error.message,
                frozen_exchange_epoch=frozen_exchange_epoch,
            )
            return PermissionMutationExecution(verified, systemic_stop=True)
        return PermissionMutationExecution(
            _failed(target, label, pre_state, error.message)
        )
    return _verify_mutation(
        target,
        mutation,
        exchange,
        label,
        pre_state,
        sleep,
        clock,
        frozen_exchange_epoch=frozen_exchange_epoch,
    )


def _run_mutation(worker, mutation: SharedMailboxDelegationMutation) -> None:
    mailbox_id = mutation.mailbox.exchange_identity
    delegate_id = mutation.delegate.exchange_identity
    if mutation.permission is ExchangePermissionKind.FULL_ACCESS:
        if mutation.operation is ExchangePermissionOperation.GRANT:
            grant_mailbox_full_access(
                worker,
                mailbox_identity=mailbox_id,
                delegate_identity=delegate_id,
                auto_mapping=mutation.auto_mapping,
            )
            return
        remove_mailbox_full_access(
            worker,
            mailbox_identity=mailbox_id,
            delegate_identity=delegate_id,
        )
        return
    if mutation.permission is ExchangePermissionKind.SEND_AS:
        if mutation.operation is ExchangePermissionOperation.GRANT:
            grant_recipient_send_as(
                worker,
                mailbox_identity=mailbox_id,
                delegate_identity=delegate_id,
            )
            return
        remove_recipient_send_as(
            worker,
            mailbox_identity=mailbox_id,
            delegate_identity=delegate_id,
        )
        return
    if mutation.operation is ExchangePermissionOperation.GRANT:
        grant_mailbox_send_on_behalf(
            worker,
            mailbox_identity=mailbox_id,
            delegate_identity=delegate_id,
        )
        return
    remove_mailbox_send_on_behalf(
        worker,
        mailbox_identity=mailbox_id,
        delegate_identity=delegate_id,
    )


def _desired_granted(mutation: SharedMailboxDelegationMutation) -> bool:
    return mutation.operation is ExchangePermissionOperation.GRANT


def _read_granted(
    exchange: ExchangeSessionService,
    mutation: SharedMailboxDelegationMutation,
    *,
    frozen_exchange_epoch: int,
) -> bool | None:
    require_frozen_exchange_session(exchange, frozen_exchange_epoch)
    worker = exchange.worker_client()
    mailbox_id = mutation.mailbox.exchange_identity
    delegate = mutation.delegate
    try:
        if mutation.permission is ExchangePermissionKind.FULL_ACCESS:
            rows = fetch_mailbox_full_access_delegates(worker, mailbox_id)
        elif mutation.permission is ExchangePermissionKind.SEND_AS:
            rows = fetch_recipient_send_as_trustees(worker, mailbox_id)
        else:
            rows = fetch_mailbox_send_on_behalf_delegates(worker, mailbox_id)
    except ExchangeError:
        return None
    return permission_list_contains_delegate(
        rows,
        delegate_exchange_identity=delegate.exchange_identity,
        delegate_object_id=delegate.object_id,
        delegate_primary_smtp=delegate.primary_smtp_address,
    )


def _verify_mutation(
    target: ActionTarget,
    mutation: SharedMailboxDelegationMutation,
    exchange: ExchangeSessionService,
    label: str,
    pre_state: str,
    sleep,
    clock,
    *,
    frozen_exchange_epoch: int,
) -> PermissionMutationExecution:
    if exchange.lifecycle_epoch != frozen_exchange_epoch:
        return _uncertain_after_session_change(target, label, pre_state)
    desired = _desired_granted(mutation)
    last: bool | None = None

    def predicate() -> bool:
        nonlocal last
        require_frozen_exchange_session(exchange, frozen_exchange_epoch)
        last = _read_granted(
            exchange, mutation, frozen_exchange_epoch=frozen_exchange_epoch
        )
        return last is desired

    try:
        matched = poll_until(
            predicate,
            timeout_s=EXCHANGE_PERMISSION_VERIFY_TIMEOUT_SECONDS,
            interval_s=EXCHANGE_PERMISSION_VERIFY_INTERVAL_SECONDS,
            sleep=sleep,
            clock=clock if clock is not None else time.monotonic,
        )
    except FrozenExchangeSessionChanged:
        return _uncertain_after_session_change(target, label, pre_state)
    if matched:
        return PermissionMutationExecution(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change=label,
                pre_state=pre_state,
                step_label=label,
            )
        )
    if last is None:
        return PermissionMutationExecution(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.UNCERTAIN,
                verification=VerificationState.UNCERTAIN,
                requested_change=label,
                pre_state=pre_state,
                safe_error=_UNCERTAIN_MESSAGE,
                step_label=label,
            ),
            systemic_stop=True,
        )
    return PermissionMutationExecution(
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.ACKNOWLEDGED_DELAYED,
            requested_change=label,
            pre_state=pre_state,
            safe_error=_DELAYED_MESSAGE,
            step_label=label,
        )
    )


def _verify_after_ambiguity(
    target: ActionTarget,
    mutation: SharedMailboxDelegationMutation,
    exchange: ExchangeSessionService,
    label: str,
    pre_state: str,
    message: str,
    *,
    frozen_exchange_epoch: int,
) -> ActionTargetResult:
    if exchange.lifecycle_epoch != frozen_exchange_epoch:
        return _uncertain_after_session_change(target, label, pre_state).result
    desired = _desired_granted(mutation)
    try:
        current = _read_granted(
            exchange, mutation, frozen_exchange_epoch=frozen_exchange_epoch
        )
    except FrozenExchangeSessionChanged:
        return _uncertain_after_session_change(target, label, pre_state).result
    if current is desired:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=label,
            pre_state=pre_state,
            safe_error=message,
            step_label=label,
        )
    if current is None:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            requested_change=label,
            pre_state=pre_state,
            safe_error=_UNCERTAIN_MESSAGE,
            step_label=label,
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        requested_change=label,
        pre_state=pre_state,
        safe_error=message,
        step_label=label,
    )


def _uncertain_after_session_change(
    target: ActionTarget,
    label: str,
    pre_state: str,
) -> PermissionMutationExecution:
    return PermissionMutationExecution(
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            requested_change=label,
            pre_state=pre_state,
            safe_error=SESSION_CHANGED_AFTER_MUTATION,
            step_label=label,
        ),
        systemic_stop=True,
    )


def _pre_state_label(mutation: SharedMailboxDelegationMutation) -> str:
    granted = mutation.operation is ExchangePermissionOperation.REMOVE
    state = "Granted" if granted else "Not granted"
    return f"{permission_label(mutation.permission)}: {state}"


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
