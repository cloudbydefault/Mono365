"""Frozen scope for Distribution List membership adds (v0.23).

This is the active Exchange DL workflow. It is membership-only: add users as
members of supported distribution lists / mail-enabled security groups.

The v0.22 distribution-group-delegation (Send As / Send on Behalf) modules remain
in the tree as dormant internal helpers and are not used by the user-facing DL
route.
"""

from __future__ import annotations

from dataclasses import dataclass

from mono365.graph.capabilities import GraphCapability

CONFIRMATION_TOKEN = "ADD MEMBERS"
GATE_BLOCK_MESSAGE = (
    "Distribution list membership state changed after preview. "
    "No members were added. Refresh and review again."
)
DYNAMIC_GROUP_UNSUPPORTED = (
    "Dynamic Distribution Group membership cannot be changed directly."
)
DIR_SYNCED_BLOCK_MESSAGE = (
    "Membership is managed by the authoritative on-premises directory."
)
ALREADY_MEMBER_LABEL = "Already a member"
ADD_MEMBER_LABEL = "Add as member"
ALL_ALREADY_MEMBERS_MESSAGE = "All selected users are already members."
ADD_STEP_LABEL = "Add member"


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
    current_is_member: bool
    block_reason: str | None = None


@dataclass(frozen=True, slots=True)
class DistributionListMembershipMutation:
    group: DistributionListGroup
    user: DistributionListUser


@dataclass(frozen=True, slots=True)
class DistributionListMembershipScope:
    tenant_id: str
    graph_generation: int
    exchange_epoch: int
    targets: tuple[DistributionListMembershipTarget, ...]
    mutations: tuple[DistributionListMembershipMutation, ...]


def capabilities_for_distribution_list_membership() -> frozenset[GraphCapability]:
    return frozenset({GraphCapability.USERS_READ})


def membership_target_object_id(group_identity: str, user_object_id: str) -> str:
    return f"{group_identity}::{user_object_id}::member"
