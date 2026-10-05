"""Global pre-mutation gate for Distribution List membership adds."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.distribution_list_membership import (
    GATE_BLOCK_MESSAGE,
    DistributionListMembershipMutation,
    DistributionListMembershipScope,
    DistributionListMembershipTarget,
)
from mono365.actions.distribution_list_membership_prepare import (
    build_distribution_list_membership_scope,
)
from mono365.actions.shared_mailbox_delegation import exchange_session_matches_frozen
from mono365.exchange.session import ExchangeSessionService


@dataclass(frozen=True, slots=True)
class DistributionListMembershipGateResult:
    block_message: str | None
    scope: DistributionListMembershipScope | None = None


def _optional_match(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return True
    return left.casefold() == right.casefold()


def _targets_match(
    left: DistributionListMembershipTarget,
    right: DistributionListMembershipTarget,
) -> bool:
    return (
        left.group.exchange_identity.casefold()
        == right.group.exchange_identity.casefold()
        and _optional_match(
            left.group.external_directory_object_id,
            right.group.external_directory_object_id,
        )
        and _optional_match(
            left.group.primary_smtp_address,
            right.group.primary_smtp_address,
        )
        and left.group.recipient_type_details.casefold()
        == right.group.recipient_type_details.casefold()
        and left.group.is_dir_synced == right.group.is_dir_synced
        and left.user.object_id.casefold() == right.user.object_id.casefold()
        and left.user.exchange_identity.casefold() == right.user.exchange_identity.casefold()
        and left.current_is_member == right.current_is_member
        and (left.block_reason or "") == (right.block_reason or "")
    )


def _mutations_match(
    frozen: tuple[DistributionListMembershipMutation, ...],
    live: tuple[DistributionListMembershipMutation, ...],
) -> bool:
    if len(frozen) != len(live):
        return False
    for left, right in zip(frozen, live, strict=True):
        if (
            left.group.exchange_identity.casefold()
            != right.group.exchange_identity.casefold()
            or left.user.object_id.casefold() != right.user.object_id.casefold()
        ):
            return False
    return True


def run_distribution_list_membership_gate(
    frozen: DistributionListMembershipScope,
    exchange: ExchangeSessionService,
    *,
    session_tenant_id: str,
    graph_generation: int,
) -> DistributionListMembershipGateResult:
    if session_tenant_id.casefold() != frozen.tenant_id.casefold():
        return DistributionListMembershipGateResult(
            "Authenticated tenant does not match the frozen membership scope."
        )
    if graph_generation != frozen.graph_generation:
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    if exchange.lifecycle_epoch != frozen.exchange_epoch:
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    if not exchange.verify_connection_active():
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    if not exchange.ensure_connected_for_tenant(frozen.tenant_id):
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)

    groups: list = []
    users: list = []
    seen_group: set[str] = set()
    seen_user: set[str] = set()
    for target in frozen.targets:
        group_key = target.group.exchange_identity.casefold()
        if group_key not in seen_group:
            seen_group.add(group_key)
            groups.append(target.group)
        user_key = target.user.object_id.casefold()
        if user_key not in seen_user:
            seen_user.add(user_key)
            users.append(target.user)

    refreshed = build_distribution_list_membership_scope(
        exchange,
        tenant_id=frozen.tenant_id,
        graph_generation=graph_generation,
        groups=tuple(groups),
        users=tuple(users),
    )
    if refreshed.block_message or refreshed.scope is None:
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)

    live_scope = refreshed.scope
    if len(live_scope.targets) != len(frozen.targets):
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    for frozen_target, live_target in zip(
        frozen.targets, live_scope.targets, strict=True
    ):
        if not _targets_match(frozen_target, live_target):
            return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    if not _mutations_match(frozen.mutations, live_scope.mutations):
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    if live_scope.exchange_epoch != frozen.exchange_epoch:
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    if not exchange_session_matches_frozen(
        exchange,
        tenant_id=frozen.tenant_id,
        exchange_epoch=frozen.exchange_epoch,
    ):
        return DistributionListMembershipGateResult(GATE_BLOCK_MESSAGE)
    return DistributionListMembershipGateResult(None, scope=live_scope)
