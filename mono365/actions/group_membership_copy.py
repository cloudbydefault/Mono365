"""Frozen scope for copying direct Graph group memberships between live users."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.tools.group_compare import (
    GroupComparisonResult,
    GroupComparisonRow,
    GroupCopyEligibility,
    GroupPresence,
)


class GroupMembershipCopyDirection(str, Enum):
    USER1_TO_USER2 = "user1_to_user2"
    USER2_TO_USER1 = "user2_to_user1"


@dataclass(frozen=True, slots=True)
class GroupMembershipCopyItem:
    group_id: str
    display_name: str
    status_label: str
    copy_eligibility: GroupCopyEligibility


@dataclass(frozen=True, slots=True)
class GroupMembershipCopyScope:
    tenant_id: str
    direction: GroupMembershipCopyDirection
    source_object_id: str
    source_display_name: str
    source_user_principal_name: str
    target_object_id: str
    target_display_name: str
    target_user_principal_name: str
    groups: tuple[GroupMembershipCopyItem, ...]


def build_group_membership_copy_scope(
    comparison: GroupComparisonResult,
    *,
    tenant_id: str,
    direction: GroupMembershipCopyDirection,
    selected_group_ids: frozenset[str],
) -> GroupMembershipCopyScope:
    if not comparison.complete:
        raise ValueError(
            "Group membership comparison is incomplete. Re-run compare before copying."
        )
    if comparison.user1.object_id.casefold() == comparison.user2.object_id.casefold():
        raise ValueError("Select two different users to copy memberships.")
    if not selected_group_ids:
        raise ValueError("Select at least one group membership to copy.")

    selected_keys = {value.casefold() for value in selected_group_ids}
    rows_by_id = {row.group_id.casefold(): row for row in comparison.rows}
    missing = selected_keys - set(rows_by_id)
    if missing:
        raise ValueError("Selected groups are not part of the current comparison.")

    items: list[GroupMembershipCopyItem] = []
    for key in sorted(selected_keys):
        row = rows_by_id[key]
        _validate_row_for_direction(row, direction)
        if row.copy_eligibility is not GroupCopyEligibility.GRAPH_COPYABLE:
            raise ValueError(
                f"Group {row.display_name} is not Graph-copyable and cannot be included."
            )
        items.append(
            GroupMembershipCopyItem(
                group_id=row.group_id,
                display_name=row.display_name,
                status_label=row.status_label,
                copy_eligibility=row.copy_eligibility,
            )
        )

    if direction is GroupMembershipCopyDirection.USER1_TO_USER2:
        source = comparison.user1
        target = comparison.user2
    else:
        source = comparison.user2
        target = comparison.user1

    return GroupMembershipCopyScope(
        tenant_id=tenant_id,
        direction=direction,
        source_object_id=source.object_id,
        source_display_name=source.display_name,
        source_user_principal_name=source.user_principal_name,
        target_object_id=target.object_id,
        target_display_name=target.display_name,
        target_user_principal_name=target.user_principal_name,
        groups=tuple(items),
    )


def _validate_row_for_direction(
    row: GroupComparisonRow,
    direction: GroupMembershipCopyDirection,
) -> None:
    if row.is_common:
        raise ValueError(
            f"Group {row.display_name} is common to both users and cannot be copied."
        )
    if direction is GroupMembershipCopyDirection.USER1_TO_USER2:
        if row.in_user1 is not GroupPresence.MEMBER or row.in_user2 is not GroupPresence.MISSING:
            raise ValueError(
                "All selected groups must be present for User 1 and missing for User 2."
            )
    else:
        if row.in_user2 is not GroupPresence.MEMBER or row.in_user1 is not GroupPresence.MISSING:
            raise ValueError(
                "All selected groups must be present for User 2 and missing for User 1."
            )


def requested_change_label(item: GroupMembershipCopyItem) -> str:
    return f"Add group: {item.display_name} [{item.group_id}]"
