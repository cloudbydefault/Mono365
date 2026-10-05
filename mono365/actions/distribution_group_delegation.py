"""Frozen scope for distribution list Send As / Send on Behalf (v0.22).

DORMANT as of v0.23: the user-facing Exchange DL tool is membership-only
(`ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS`). This module and the related
delegation prepare/gate/execution helpers remain for existing tests and a
possible later cleanup. Do not wire them back into the Exchange hub.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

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
MEMBERSHIP_ADD_LABEL = "Add group membership"
MEMBERSHIP_ALREADY_MEMBER_LABEL = "Already a member"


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
    current_is_member: bool = False


@dataclass(frozen=True, slots=True)
class DistributionGroupDelegationMutation:
    group: DistributionGroupDelegationGroup
    delegate: SharedMailboxDelegate
    permission: ExchangePermissionKind
    operation: ExchangePermissionOperation


@dataclass(frozen=True, slots=True)
class DistributionGroupMembershipMutation:
    group: DistributionGroupDelegationGroup
    delegate: SharedMailboxDelegate


@dataclass(frozen=True, slots=True)
class DistributionGroupExecutionStep:
    kind: Literal["membership", "permission"]
    membership: DistributionGroupMembershipMutation | None = None
    permission: DistributionGroupDelegationMutation | None = None


@dataclass(frozen=True, slots=True)
class DistributionGroupDelegationScope:
    tenant_id: str
    graph_generation: int
    exchange_epoch: int
    resource_kind: ExchangeDelegationResourceKind
    add_delegates_as_members: bool
    targets: tuple[DistributionGroupDelegationTarget, ...]
    mutations: tuple[DistributionGroupDelegationMutation, ...]
    membership_mutations: tuple[DistributionGroupMembershipMutation, ...]
    execution_steps: tuple[DistributionGroupExecutionStep, ...]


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


def dl_membership_target_object_id(
    group_identity: str,
    delegate_object_id: str,
) -> str:
    return target_object_id(
        group_identity,
        delegate_object_id,
        ExchangePermissionKind.GROUP_MEMBERSHIP,
    )


def dl_membership_step_label() -> str:
    return MEMBERSHIP_ADD_LABEL
