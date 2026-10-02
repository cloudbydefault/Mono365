"""Global pre-mutation gate for shared mailbox delegation."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.shared_mailbox_delegation import (
    GATE_BLOCK_MESSAGE,
    SharedMailboxDelegationMutation,
    SharedMailboxDelegationScope,
    SharedMailboxDelegationTarget,
    exchange_session_matches_frozen,
)
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
)
from mono365.exchange.session import ExchangeSessionService


@dataclass(frozen=True, slots=True)
class SharedMailboxGateResult:
    block_message: str | None
    scope: SharedMailboxDelegationScope | None = None


def _permission_tuple(
    target: SharedMailboxDelegationTarget,
) -> tuple[bool, bool, bool]:
    return (
        target.current_full_access,
        target.current_send_as,
        target.current_send_on_behalf,
    )


def _optional_match(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return True
    return left.casefold() == right.casefold()


def _targets_match(
    left: SharedMailboxDelegationTarget,
    right: SharedMailboxDelegationTarget,
) -> bool:
    return (
        left.mailbox.exchange_identity.casefold()
        == right.mailbox.exchange_identity.casefold()
        and _optional_match(
            left.mailbox.external_directory_object_id,
            right.mailbox.external_directory_object_id,
        )
        and _optional_match(
            left.mailbox.primary_smtp_address,
            right.mailbox.primary_smtp_address,
        )
        and left.delegate.object_id.casefold() == right.delegate.object_id.casefold()
        and left.delegate.exchange_identity.casefold()
        == right.delegate.exchange_identity.casefold()
        and _permission_tuple(left) == _permission_tuple(right)
        and left.requested_changes == right.requested_changes
    )


def _mutations_match(
    frozen: tuple[SharedMailboxDelegationMutation, ...],
    live: tuple[SharedMailboxDelegationMutation, ...],
) -> bool:
    if len(frozen) != len(live):
        return False
    for left, right in zip(frozen, live, strict=True):
        if (
            left.mailbox.exchange_identity.casefold()
            != right.mailbox.exchange_identity.casefold()
            or left.delegate.object_id.casefold()
            != right.delegate.object_id.casefold()
            or left.permission != right.permission
            or left.operation != right.operation
            or left.auto_mapping != right.auto_mapping
        ):
            return False
    return True


def run_shared_mailbox_delegation_gate(
    frozen: SharedMailboxDelegationScope,
    exchange: ExchangeSessionService,
    *,
    session_tenant_id: str,
    graph_generation: int,
) -> SharedMailboxGateResult:
    if session_tenant_id.casefold() != frozen.tenant_id.casefold():
        return SharedMailboxGateResult(
            "Authenticated tenant does not match the frozen delegation scope."
        )
    if graph_generation != frozen.graph_generation:
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    if exchange.lifecycle_epoch != frozen.exchange_epoch:
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    if not exchange.verify_connection_active():
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    if not exchange.ensure_connected_for_tenant(frozen.tenant_id):
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)

    requested_by_pair: dict[
        tuple[str, str],
        tuple,
    ] = {}
    mailboxes: list = []
    delegates: list = []
    seen_mailbox: set[str] = set()
    seen_delegate: set[str] = set()
    for target in frozen.targets:
        mb_key = target.mailbox.exchange_identity.casefold()
        if mb_key not in seen_mailbox:
            seen_mailbox.add(mb_key)
            mailboxes.append(target.mailbox)
        del_key = target.delegate.object_id.casefold()
        if del_key not in seen_delegate:
            seen_delegate.add(del_key)
            delegates.append(target.delegate)
        requested_by_pair[(mb_key, del_key)] = target.requested_changes

    refreshed = build_shared_mailbox_delegation_scope(
        exchange,
        tenant_id=frozen.tenant_id,
        graph_generation=graph_generation,
        mailboxes=tuple(mailboxes),
        delegates=tuple(delegates),
        requested_by_pair=requested_by_pair,
    )
    if refreshed.block_message or refreshed.scope is None:
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)

    live_scope = refreshed.scope
    if len(live_scope.targets) != len(frozen.targets):
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    for frozen_target, live_target in zip(
        frozen.targets, live_scope.targets, strict=True
    ):
        if not _targets_match(frozen_target, live_target):
            return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    if not _mutations_match(frozen.mutations, live_scope.mutations):
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    if live_scope.exchange_epoch != frozen.exchange_epoch:
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    if not exchange_session_matches_frozen(
        exchange,
        tenant_id=frozen.tenant_id,
        exchange_epoch=frozen.exchange_epoch,
    ):
        return SharedMailboxGateResult(GATE_BLOCK_MESSAGE)
    return SharedMailboxGateResult(None, scope=live_scope)
