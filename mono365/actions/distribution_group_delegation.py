"""Frozen scope for distribution list Send As / Send on Behalf (v0.22)."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.shared_mailbox_delegation import (
    CONFIRMATION_TOKEN,
    ExchangeDelegationResourceKind,
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegate,
    SharedMailboxPermissionChange,
    mutation_step_label,
    operation_label,
    permission_label,
    target_object_id,
)
from mono365.graph.capabilities import GraphCapability

GATE_BLOCK_MESSAGE = (
    "Distribution list permission state changed after preview. "
    "No permissions were modified. Refresh and review again."
)
REMOVAL_WARNING = (
    "This operation removes existing Exchange delegation permissions."
)
DYNAMIC_GROUP_UNSUPPORTED = (
    "Dynamic Distribution Groups are not supported in this version."
)


@dataclass(frozen=True, slots=True)
class DistributionGroupDelegationGroup:
    exchange_identity: str
    display_name: str
    alias: str | None
    primary_smtp_address: str | None
    external_directory_object_id: str | None
    recipient_type_details: str
    is_dir_synced: bool = False


@dataclass(frozen=True, slots=True)
class DistributionGroupDelegationTarget:
    group: DistributionGroupDelegationGroup
    delegate: SharedMailboxDelegate
    current_send_as: bool
    current_send_on_behalf: bool
    requested_changes: tuple[SharedMailboxPermissionChange, ...]


@dataclass(frozen=True, slots=True)
class DistributionGroupDelegationMutation:
    group: DistributionGroupDelegationGroup
    delegate: SharedMailboxDelegate
    permission: ExchangePermissionKind
    operation: ExchangePermissionOperation


@dataclass(frozen=True, slots=True)
class DistributionGroupDelegationScope:
    tenant_id: str
    graph_generation: int
    exchange_epoch: int
    resource_kind: ExchangeDelegationResourceKind
    targets: tuple[DistributionGroupDelegationTarget, ...]
    mutations: tuple[DistributionGroupDelegationMutation, ...]


def capabilities_for_distribution_group_scope() -> frozenset[GraphCapability]:
    return frozenset({GraphCapability.USERS_READ})


def dl_mutation_step_label(mutation: DistributionGroupDelegationMutation) -> str:
    return f"{operation_label(mutation.operation)} {permission_label(mutation.permission)}"


def dl_target_object_id(
    group_identity: str,
    delegate_object_id: str,
    permission: ExchangePermissionKind,
) -> str:
    return target_object_id(group_identity, delegate_object_id, permission)
