"""Direct group membership comparison for Tools (v0.11A read-only).

v0.11B copy mutations must freeze tenant ID, source/target user object IDs,
selected group object IDs, revalidate memberships and metadata, refuse
dynamic/synced/unsupported groups, verify POST results, handle ambiguous
network outcomes by re-reading membership, require explicit confirmation,
and append Activity audit records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.offboarding_inventory import (
    ExchangeGroupKind,
    GroupMembershipAction,
    GroupMembershipInventory,
)
from mono365.actions.assisted_resolution import normalize_identity_text
from mono365.graph.models import LiveUser


class GroupPresence(str, Enum):
    MEMBER = "member"
    MISSING = "missing"


class GroupCopyEligibility(str, Enum):
    GRAPH_COPYABLE = "graph_copyable"
    EXCHANGE_MANAGED = "exchange_managed"
    PRIVILEGED = "privileged"
    PROTECTED = "protected"


@dataclass(frozen=True, slots=True)
class UserGroupMembershipSet:
    object_id: str
    display_name: str
    user_principal_name: str
    account_enabled: bool | None
    groups: tuple[GroupMembershipInventory, ...]
    membership_complete: bool
    metadata_complete: bool

    @property
    def discovery_complete(self) -> bool:
        return self.membership_complete and self.metadata_complete


@dataclass(frozen=True, slots=True)
class GroupComparisonRow:
    group_id: str
    display_name: str
    status_label: str
    in_user1: GroupPresence
    in_user2: GroupPresence
    copy_eligibility: GroupCopyEligibility
    copy_to_user1_eligibility: GroupCopyEligibility | None
    copy_to_user2_eligibility: GroupCopyEligibility | None
    protection_reason: str | None
    exchange_group_kind: ExchangeGroupKind = ExchangeGroupKind.NONE
    exchange_primary_smtp: str | None = None

    @property
    def is_common(self) -> bool:
        return (
            self.in_user1 is GroupPresence.MEMBER
            and self.in_user2 is GroupPresence.MEMBER
        )

    @property
    def is_difference(self) -> bool:
        return not self.is_common


@dataclass(frozen=True, slots=True)
class GroupComparisonResult:
    user1: UserGroupMembershipSet
    user2: UserGroupMembershipSet
    rows: tuple[GroupComparisonRow, ...]
    common_count: int
    only_user1_count: int
    only_user2_count: int
    protected_count: int
    complete: bool
    incomplete_message: str | None


def membership_set_from_live(
    live: LiveUser,
    read_groups: tuple[GroupMembershipInventory, ...],
    *,
    membership_complete: bool,
    metadata_complete: bool,
) -> UserGroupMembershipSet:
    return UserGroupMembershipSet(
        object_id=live.id,
        display_name=live.display_name or "—",
        user_principal_name=live.user_principal_name or "—",
        account_enabled=live.account_enabled,
        groups=read_groups,
        membership_complete=membership_complete,
        metadata_complete=metadata_complete,
    )


def compare_group_memberships(
    user1: UserGroupMembershipSet,
    user2: UserGroupMembershipSet,
) -> GroupComparisonResult:
    if user1.object_id.casefold() == user2.object_id.casefold():
        raise ValueError("Select two different users to compare.")

    by_id1 = {item.group_id.casefold(): item for item in user1.groups if item.group_id}
    by_id2 = {item.group_id.casefold(): item for item in user2.groups if item.group_id}
    all_ids = sorted(set(by_id1) | set(by_id2))

    rows: list[GroupComparisonRow] = []
    common = only1 = only2 = protected = 0

    for key in all_ids:
        g1 = by_id1.get(key)
        g2 = by_id2.get(key)
        inventory = g1 or g2
        assert inventory is not None
        in1 = GroupPresence.MEMBER if g1 else GroupPresence.MISSING
        in2 = GroupPresence.MEMBER if g2 else GroupPresence.MISSING
        if in1 is GroupPresence.MEMBER and in2 is GroupPresence.MEMBER:
            common += 1
        elif g1 and not g2:
            only1 += 1
        elif g2 and not g1:
            only2 += 1

        eligibility = copy_eligibility_for_add(inventory)
        if eligibility is not GroupCopyEligibility.GRAPH_COPYABLE:
            protected += 1

        copy_to_1 = eligibility if in1 is GroupPresence.MISSING else None
        copy_to_2 = eligibility if in2 is GroupPresence.MISSING else None

        rows.append(
            GroupComparisonRow(
                group_id=inventory.group_id,
                display_name=inventory.display_name,
                status_label=inventory.status_label,
                in_user1=in1,
                in_user2=in2,
                copy_eligibility=eligibility,
                copy_to_user1_eligibility=copy_to_1,
                copy_to_user2_eligibility=copy_to_2,
                protection_reason=inventory.protection_reason,
                exchange_group_kind=inventory.exchange_group_kind,
                exchange_primary_smtp=inventory.exchange_primary_smtp,
            )
        )

    rows.sort(key=_row_sort_key)
    complete = user1.discovery_complete and user2.discovery_complete
    incomplete_message = _incomplete_message(user1, user2) if not complete else None

    return GroupComparisonResult(
        user1=user1,
        user2=user2,
        rows=tuple(rows),
        common_count=common,
        only_user1_count=only1,
        only_user2_count=only2,
        protected_count=protected,
        complete=complete,
        incomplete_message=incomplete_message,
    )


def copy_eligibility_for_add(
    group: GroupMembershipInventory,
) -> GroupCopyEligibility:
    if group.is_role_assignable:
        return GroupCopyEligibility.PRIVILEGED
    if group.exchange_managed:
        return GroupCopyEligibility.EXCHANGE_MANAGED
    if group.action is GroupMembershipAction.REMOVABLE:
        return GroupCopyEligibility.GRAPH_COPYABLE
    return GroupCopyEligibility.PROTECTED


def copy_status_label(
    eligibility: GroupCopyEligibility | None,
    *,
    exchange_connected: bool = True,
    direction_user_label: str | None = None,
) -> str:
    if eligibility is None:
        return "—"
    if eligibility is GroupCopyEligibility.GRAPH_COPYABLE:
        return "Graph copyable"
    if eligibility is GroupCopyEligibility.EXCHANGE_MANAGED:
        if direction_user_label:
            if exchange_connected:
                return f"{direction_user_label} · Exchange Online"
            return "Exchange-managed · Connect Exchange Online"
        if exchange_connected:
            return "Exchange Online"
        return "Exchange-managed · Connect Exchange Online"
    if eligibility is GroupCopyEligibility.PRIVILEGED:
        return "Privileged"
    return "Protected"


def exchange_row_executable(row: GroupComparisonRow) -> bool:
    if row.copy_eligibility is not GroupCopyEligibility.EXCHANGE_MANAGED:
        return False
    if row.exchange_group_kind not in {
        ExchangeGroupKind.DISTRIBUTION,
        ExchangeGroupKind.MAIL_ENABLED_SECURITY,
    }:
        return False
    return bool(row.exchange_primary_smtp)


def membership_presence_label(presence: GroupPresence) -> str:
    return "Member" if presence is GroupPresence.MEMBER else "Missing"


def _row_sort_key(row: GroupComparisonRow) -> tuple:
    return (
        1 if row.is_common else 0,
        normalize_identity_text(row.display_name),
        row.group_id.casefold(),
    )


def _incomplete_message(
    user1: UserGroupMembershipSet,
    user2: UserGroupMembershipSet,
) -> str:
    parts: list[str] = []
    if not user1.membership_complete:
        parts.append(f"{user1.display_name}: membership list incomplete")
    if not user1.metadata_complete:
        parts.append(f"{user1.display_name}: group metadata incomplete")
    if not user2.membership_complete:
        parts.append(f"{user2.display_name}: membership list incomplete")
    if not user2.metadata_complete:
        parts.append(f"{user2.display_name}: group metadata incomplete")
    return "; ".join(parts) if parts else "Comparison incomplete"
