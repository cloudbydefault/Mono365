"""Frozen scope for shared mailbox delegation (v0.21)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.graph.capabilities import GraphCapability

CONFIRMATION_TOKEN = "EXCHANGE PERMISSIONS"
GATE_BLOCK_MESSAGE = (
    "Shared mailbox permission state changed after preview. "
    "No permissions were modified. Refresh and review again."
)
SESSION_CHANGED_BEFORE_MUTATION = (
    "Exchange Online session changed after review. "
    "No further permissions were modified. Refresh and review again."
)
SESSION_CHANGED_AFTER_MUTATION = (
    "Exchange session changed after the permission request. "
    "Verify the target state before retrying."
)


class FrozenExchangeSessionChanged(Exception):
    """Exchange lifecycle epoch no longer matches the frozen delegation scope."""


def exchange_session_matches_frozen(
    exchange,
    *,
    tenant_id: str,
    exchange_epoch: int,
) -> bool:
    return (
        exchange.lifecycle_epoch == exchange_epoch
        and exchange.verify_connection_active()
        and exchange.ensure_connected_for_tenant(tenant_id)
    )


def require_frozen_exchange_session(exchange, frozen_exchange_epoch: int) -> None:
    if exchange.lifecycle_epoch != frozen_exchange_epoch:
        raise FrozenExchangeSessionChanged()


REMOVAL_WARNING = (
    "This operation removes existing Exchange delegation permissions."
)
AUTOMAP_HELP = (
    "Auto-mapping normally causes Outlook to add the shared mailbox "
    "automatically for the delegate. Auto-mapping applies to new Full Access grants only."
)

EXCHANGE_PERMISSION_VERIFY_TIMEOUT_SECONDS = 30.0
EXCHANGE_PERMISSION_VERIFY_INTERVAL_SECONDS = 2.0


class ExchangeDelegationResourceKind(str, Enum):
    """Resource receiving delegation; DL Send As/Behalf planned v0.22."""

    SHARED_MAILBOX = "shared_mailbox"
    DISTRIBUTION_LIST = "distribution_list"


class ExchangePermissionKind(str, Enum):
    FULL_ACCESS = "full_access"
    SEND_AS = "send_as"
    SEND_ON_BEHALF = "send_on_behalf"
    GROUP_MEMBERSHIP = "group_membership"


class ExchangePermissionOperation(str, Enum):
    NO_CHANGE = "no_change"
    GRANT = "grant"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True)
class SharedMailboxDelegationMailbox:
    exchange_identity: str
    display_name: str
    primary_smtp_address: str | None
    external_directory_object_id: str | None


@dataclass(frozen=True, slots=True)
class SharedMailboxDelegate:
    exchange_identity: str
    object_id: str
    display_name: str
    user_principal_name: str | None
    primary_smtp_address: str | None


@dataclass(frozen=True, slots=True)
class SharedMailboxPermissionChange:
    permission: ExchangePermissionKind
    operation: ExchangePermissionOperation
    auto_mapping: bool = True


@dataclass(frozen=True, slots=True)
class SharedMailboxDelegationTarget:
    mailbox: SharedMailboxDelegationMailbox
    delegate: SharedMailboxDelegate
    current_full_access: bool
    current_send_as: bool
    current_send_on_behalf: bool
    requested_changes: tuple[SharedMailboxPermissionChange, ...]


@dataclass(frozen=True, slots=True)
class SharedMailboxDelegationMutation:
    mailbox: SharedMailboxDelegationMailbox
    delegate: SharedMailboxDelegate
    permission: ExchangePermissionKind
    operation: ExchangePermissionOperation
    auto_mapping: bool


@dataclass(frozen=True, slots=True)
class SharedMailboxDelegationScope:
    tenant_id: str
    graph_generation: int
    exchange_epoch: int
    resource_kind: ExchangeDelegationResourceKind
    targets: tuple[SharedMailboxDelegationTarget, ...]
    mutations: tuple[SharedMailboxDelegationMutation, ...]


def capabilities_for_shared_mailbox_scope() -> frozenset[GraphCapability]:
    return frozenset({GraphCapability.USERS_READ})


def permission_label(kind: ExchangePermissionKind) -> str:
    if kind is ExchangePermissionKind.FULL_ACCESS:
        return "Full Access"
    if kind is ExchangePermissionKind.SEND_AS:
        return "Send As"
    if kind is ExchangePermissionKind.GROUP_MEMBERSHIP:
        return "Group membership"
    return "Send on Behalf"


def operation_label(operation: ExchangePermissionOperation) -> str:
    if operation is ExchangePermissionOperation.GRANT:
        return "Grant"
    if operation is ExchangePermissionOperation.REMOVE:
        return "Remove"
    return "No change"


def mutation_step_label(mutation: SharedMailboxDelegationMutation) -> str:
    return (
        f"{operation_label(mutation.operation)} "
        f"{permission_label(mutation.permission)}"
    )


def target_object_id(
    mailbox_identity: str,
    delegate_object_id: str,
    permission: ExchangePermissionKind,
) -> str:
    return f"{mailbox_identity}::{delegate_object_id}::{permission.value}"
