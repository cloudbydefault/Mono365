"""Exchange verification enrichment for offboarding group inventory."""

from __future__ import annotations

from dataclasses import replace

from mono365.actions.offboarding_inventory import (
    GroupMembershipInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.exchange.discovery import (
    fetch_distribution_group,
    fetch_distribution_group_members,
    member_list_contains_user,
)
from mono365.exchange.session import ExchangeSessionService, normalize_tenant_id
from mono365.exchange.worker import ExchangeWorkerClient


def enrich_inventory_exchange_verification(
    inventory: OffboardingInventory,
    exchange: ExchangeSessionService,
    *,
    graph_tenant_id: str,
) -> OffboardingInventory:
    if not exchange.ensure_connected_for_tenant(graph_tenant_id):
        return inventory
    worker = exchange.worker_client()
    users: list[OffboardingUserInventory] = []
    for user in inventory.users:
        users.append(_verify_user_groups(user, worker, graph_tenant_id))
    return OffboardingInventory(
        users=tuple(users),
        group_execution_scope=inventory.group_execution_scope,
    )


def _verify_user_groups(
    user: OffboardingUserInventory,
    worker: ExchangeWorkerClient,
    graph_tenant_id: str,
) -> OffboardingUserInventory:
    updated: list[GroupMembershipInventory] = []
    for group in user.groups:
        if not group.exchange_managed:
            updated.append(group)
            continue
        updated.append(_verify_exchange_group(user, group, worker, graph_tenant_id))
    return replace(user, groups=tuple(updated))


def _verify_exchange_group(
    user: OffboardingUserInventory,
    group: GroupMembershipInventory,
    worker: ExchangeWorkerClient,
    graph_tenant_id: str,
) -> GroupMembershipInventory:
    identity = group.exchange_primary_smtp or group.display_name or group.group_id
    try:
        snapshot = fetch_distribution_group(worker, identity)
    except Exception as error:
        return _with_exchange_state(
            group,
            verified=False,
            error=str(error),
        )
    if snapshot.is_dynamic:
        return _with_exchange_state(
            group,
            verified=False,
            error="Dynamic Distribution Group",
            protection_reason="Dynamic Distribution Group",
            status_label="Dynamic Distribution",
            exchange_managed=False,
        )
    try:
        members = fetch_distribution_group_members(worker, snapshot.identity)
    except Exception as error:
        return _with_exchange_state(
            group,
            verified=False,
            error=str(error),
            canonical_identity=snapshot.identity,
        )
    user_mail = user.user_principal_name or None
    if not member_list_contains_user(
        members,
        user_object_id=user.object_id,
        user_mail=user_mail,
    ):
        return _with_exchange_state(
            group,
            verified=False,
            error="Target is not a current Exchange group member.",
            canonical_identity=snapshot.identity,
        )
    return _with_exchange_state(
        group,
        verified=True,
        error=None,
        canonical_identity=snapshot.identity,
        primary_smtp=snapshot.primary_smtp_address or group.exchange_primary_smtp,
    )


def _with_exchange_state(
    group: GroupMembershipInventory,
    *,
    verified: bool,
    error: str | None,
    canonical_identity: str | None = None,
    primary_smtp: str | None = None,
    protection_reason: str | None = None,
    status_label: str | None = None,
    exchange_managed: bool | None = None,
) -> GroupMembershipInventory:
    return GroupMembershipInventory(
        group_id=group.group_id,
        display_name=group.display_name,
        action=group.action,
        protection_reason=protection_reason or group.protection_reason,
        status_label=status_label or group.status_label,
        is_role_assignable=group.is_role_assignable,
        exchange_managed=(
            exchange_managed if exchange_managed is not None else group.exchange_managed
        ),
        exchange_group_kind=group.exchange_group_kind,
        exchange_primary_smtp=primary_smtp or group.exchange_primary_smtp,
        exchange_verified=verified,
        exchange_verification_error=error,
        exchange_canonical_identity=canonical_identity or group.exchange_canonical_identity,
    )


def exchange_cleanup_available(
    exchange: ExchangeSessionService,
    graph_tenant_id: str,
) -> bool:
    if not exchange.ensure_connected_for_tenant(graph_tenant_id):
        return False
    if not exchange.verify_connection_active():
        return False
    bound = exchange.state.bound_graph_tenant_id
    return normalize_tenant_id(bound) == normalize_tenant_id(graph_tenant_id)
