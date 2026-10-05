"""Frozen scope for Distribution List membership add/remove (v0.24).

This is the active Exchange DL workflow. It is membership-only: add or remove
users as members of supported distribution lists / mail-enabled security groups.

The v0.22 distribution-group-delegation (Send As / Send on Behalf) modules remain
in the tree as dormant internal helpers and are not used by the user-facing DL
route.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.graph.capabilities import GraphCapability

CONFIRMATION_TOKEN = "APPLY MEMBERSHIP"
GATE_BLOCK_MESSAGE = (
    "Distribution list membership state changed after preview. "
    "No membership changes were applied. Refresh and review again."
)
OVERLAP_BLOCK_MESSAGE = (
    "The same distribution list cannot be selected for both Add and Remove."
)
DYNAMIC_GROUP_UNSUPPORTED = (
    "Dynamic Distribution Group membership cannot be changed directly."
)
DIR_SYNCED_BLOCK_MESSAGE = (
    "Membership is managed by the authoritative on-premises directory."
)
ALREADY_MEMBER_LABEL = "Already a member"
ALREADY_NOT_MEMBER_LABEL = "Already not a member"
ADD_MEMBER_LABEL = "Add as member"
REMOVE_MEMBER_LABEL = "Remove membership"
ALL_ALREADY_MEMBERS_MESSAGE = "All selected users are already members."
ALL_ALREADY_NOT_MEMBERS_MESSAGE = "All selected users are already not members."
ALL_SATISFIED_MESSAGE = (
    "All selected membership changes are already in the desired state."
)
ADD_STEP_LABEL = "Add member"
REMOVE_STEP_LABEL = "Remove member"


class DistributionListMembershipChangeKind(str, Enum):
    ADD = "add"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True)
class DistributionListGroup:
    exchange_identity: str
    display_name: str
    alias: str | None
    primary_smtp_address: str | None
    external_directory_object_id: str | None
    recipient_type_details: str
    is_dir_synced: bool = False


@dataclass(frozen=True, slots=True)
class DistributionListUser:
    exchange_identity: str
    object_id: str
    display_name: str
    user_principal_name: str | None
    primary_smtp_address: str | None


@dataclass(frozen=True, slots=True)
class DistributionListMembershipTarget:
    group: DistributionListGroup
    user: DistributionListUser
    change_kind: DistributionListMembershipChangeKind
    current_is_member: bool
    block_reason: str | None = None


@dataclass(frozen=True, slots=True)
class DistributionListMembershipMutation:
    group: DistributionListGroup
    user: DistributionListUser
    change_kind: DistributionListMembershipChangeKind


@dataclass(frozen=True, slots=True)
class DistributionListMembershipScope:
    tenant_id: str
    graph_generation: int
    exchange_epoch: int
    add_groups: tuple[DistributionListGroup, ...]
    remove_groups: tuple[DistributionListGroup, ...]
    targets: tuple[DistributionListMembershipTarget, ...]
    mutations: tuple[DistributionListMembershipMutation, ...]


def capabilities_for_distribution_list_membership() -> frozenset[GraphCapability]:
    return frozenset({GraphCapability.USERS_READ})


def membership_target_object_id(
    group_identity: str,
    user_object_id: str,
    change_kind: DistributionListMembershipChangeKind = DistributionListMembershipChangeKind.ADD,
) -> str:
    return f"{group_identity}::{user_object_id}::{change_kind.value}"


def group_selection_key(group: DistributionListGroup) -> str:
    if group.external_directory_object_id:
        return group.external_directory_object_id.casefold()
    return group.exchange_identity.casefold()


def validate_add_remove_overlap(
    add_groups: tuple[DistributionListGroup, ...],
    remove_groups: tuple[DistributionListGroup, ...],
) -> str | None:
    add_keys = {group_selection_key(group) for group in add_groups}
    remove_keys = {group_selection_key(group) for group in remove_groups}
    if add_keys & remove_keys:
        return OVERLAP_BLOCK_MESSAGE
    return None
