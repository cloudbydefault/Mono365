"""Strict Graph collection reads for delete-user protection only."""

from __future__ import annotations

from mono365.graph.client import GraphClient
from mono365.graph.group_membership_read import DirectGroupMembershipReadResult, read_direct_group_memberships
from mono365.graph.offboarding_advanced_read import (
    discover_direct_directory_roles,
    discover_eligible_directory_roles,
)
from mono365.graph.user_delete_pim_groups_read import (
    PimGroupEligibilityScheduleInventory,
    discover_pim_group_eligibility_schedule_instances,
)
from mono365.actions.offboarding_advanced_inventory import (
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
)

_STRICT = True


def discover_direct_directory_roles_for_delete(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[DirectoryRoleAssignmentInventory, ...], bool, str | None]:
    return discover_direct_directory_roles(
        client,
        object_id,
        strict_collection=_STRICT,
    )


def discover_eligible_directory_roles_for_delete(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[EligibleRoleAssignmentInventory, ...], bool, str | None]:
    return discover_eligible_directory_roles(
        client,
        object_id,
        strict_collection=_STRICT,
    )


def read_direct_group_memberships_for_delete(
    client: GraphClient,
    object_id: str,
) -> DirectGroupMembershipReadResult:
    return read_direct_group_memberships(
        client,
        object_id,
        strict_collection=_STRICT,
    )


def discover_pim_group_eligibility_for_delete(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[PimGroupEligibilityScheduleInventory, ...], bool, str | None]:
    return discover_pim_group_eligibility_schedule_instances(
        client,
        object_id,
        strict_collection=_STRICT,
    )
