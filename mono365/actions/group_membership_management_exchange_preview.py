"""Exchange validation during manage-memberships scope preparation."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipManagementItem,
)
from mono365.exchange.discovery import fetch_distribution_group
from mono365.exchange.errors import ExchangeError
from mono365.exchange.group_validation import validate_exchange_group_for_membership_change
from mono365.exchange.session import ExchangeSessionService


def enrich_exchange_item_for_scope(
    item: GroupMembershipManagementItem,
    *,
    exchange: ExchangeSessionService,
    tenant_id: str,
) -> GroupMembershipManagementItem:
    if item.backend is not GroupMembershipBackend.EXCHANGE:
        return item
    if not exchange.verify_connection_active():
        raise ValueError(
            "Connect Exchange Online in Settings before managing Exchange groups."
        )
    if not exchange.ensure_connected_for_tenant(tenant_id):
        raise ValueError(
            "Exchange Online must be connected to the same tenant as Microsoft Graph."
        )
    identity = item.exchange_primary_smtp
    if not identity:
        raise ValueError(
            f"Exchange group “{item.display_name}” has no primary SMTP address."
        )
    worker = exchange.worker_client()
    try:
        snapshot = fetch_distribution_group(worker, identity)
    except ExchangeError as error:
        raise ValueError(error.message) from None
    block = validate_exchange_group_for_membership_change(
        snapshot,
        frozen_graph_group_id=item.group_id,
        frozen_exchange_kind=item.exchange_group_kind,
    )
    if block:
        raise ValueError(block)
    canonical = snapshot.identity or snapshot.primary_smtp_address or identity
    return GroupMembershipManagementItem(
        change_kind=item.change_kind,
        group_id=item.group_id,
        display_name=item.display_name,
        status_label=item.status_label,
        backend=item.backend,
        exchange_group_kind=item.exchange_group_kind,
        exchange_primary_smtp=item.exchange_primary_smtp or snapshot.primary_smtp_address,
        exchange_canonical_identity=canonical,
    )
