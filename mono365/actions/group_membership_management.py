"""Frozen scope for managing direct group memberships (add/remove)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.offboarding_inventory import ExchangeGroupKind, GroupMembershipAction
from mono365.graph.capabilities import GraphCapability
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add


class GroupMembershipChangeKind(str, Enum):
    ADD = "add"
    REMOVE = "remove"


class GroupMembershipBackend(str, Enum):
    GRAPH = "graph"
    EXCHANGE = "exchange"


_BASE_CAPABILITIES = frozenset(
    {
        GraphCapability.USERS_READ,
        GraphCapability.GROUP_MEMBERS_READ,
        GraphCapability.GROUPS_READ,
    }
)


@dataclass(frozen=True, slots=True)
class GroupMembershipManagementItem:
    change_kind: GroupMembershipChangeKind
    group_id: str
    display_name: str
    status_label: str
    backend: GroupMembershipBackend
    exchange_group_kind: ExchangeGroupKind = ExchangeGroupKind.NONE
    exchange_primary_smtp: str | None = None
    exchange_canonical_identity: str | None = None


@dataclass(frozen=True, slots=True)
class GroupMembershipManagementTarget:
    object_id: str
    display_name: str
    user_principal_name: str


@dataclass(frozen=True, slots=True)
class GroupMembershipTargetPreview:
    object_id: str
    display_name: str
    add_missing: int
    add_already_member: int
    remove_member: int
    remove_already_missing: int


@dataclass(frozen=True, slots=True)
class GroupMembershipManagementScope:
    tenant_id: str
    targets: tuple[GroupMembershipManagementTarget, ...]
    add_items: tuple[GroupMembershipManagementItem, ...]
    remove_items: tuple[GroupMembershipManagementItem, ...]
    target_previews: tuple[GroupMembershipTargetPreview, ...] = ()


def all_scope_items(
    scope: GroupMembershipManagementScope,
) -> tuple[GroupMembershipManagementItem, ...]:
    return (*scope.add_items, *scope.remove_items)


def capabilities_for_management_scope(
    scope: GroupMembershipManagementScope,
) -> frozenset[GraphCapability]:
    caps = set(_BASE_CAPABILITIES)
    if any(item.backend is GroupMembershipBackend.GRAPH for item in all_scope_items(scope)):
        caps.add(GraphCapability.GROUP_MEMBERS_READWRITE)
    return frozenset(caps)


def scope_requires_exchange(scope: GroupMembershipManagementScope) -> bool:
    return any(
        item.backend is GroupMembershipBackend.EXCHANGE for item in all_scope_items(scope)
    )


def validate_mutual_exclusion(
    add_group_ids: frozenset[str],
    remove_group_ids: frozenset[str],
) -> None:
    overlap = {value.casefold() for value in add_group_ids} & {
        value.casefold() for value in remove_group_ids
    }
    if overlap:
        raise ValueError(
            "The same group cannot be selected for both Add and Remove."
        )


def item_from_classified(
    classified,
    *,
    change_kind: GroupMembershipChangeKind,
) -> GroupMembershipManagementItem:
    eligibility = copy_eligibility_for_add(classified)
    if classified.is_role_assignable:
        raise ValueError(
            f"Role-assignable group “{classified.display_name}” cannot be managed here."
        )
    if eligibility is GroupCopyEligibility.PRIVILEGED:
        raise ValueError(
            f"Privileged group “{classified.display_name}” cannot be managed here."
        )
    if eligibility is GroupCopyEligibility.PROTECTED:
        reason = classified.protection_reason or "Protected"
        raise ValueError(f"Group “{classified.display_name}” is not manageable ({reason}).")
    if eligibility is GroupCopyEligibility.GRAPH_COPYABLE:
        if classified.action is not GroupMembershipAction.REMOVABLE:
            raise ValueError(
                f"Group “{classified.display_name}” is not Graph-manageable."
            )
        backend = GroupMembershipBackend.GRAPH
    elif eligibility is GroupCopyEligibility.EXCHANGE_MANAGED:
        backend = GroupMembershipBackend.EXCHANGE
    else:
        raise ValueError(f"Group “{classified.display_name}” is not manageable.")
    return GroupMembershipManagementItem(
        change_kind=change_kind,
        group_id=classified.group_id,
        display_name=classified.display_name,
        status_label=classified.status_label,
        backend=backend,
        exchange_group_kind=classified.exchange_group_kind,
        exchange_primary_smtp=classified.exchange_primary_smtp,
    )


def requested_change_label(item: GroupMembershipManagementItem) -> str:
    verb = "Add" if item.change_kind is GroupMembershipChangeKind.ADD else "Remove"
    if item.backend is GroupMembershipBackend.EXCHANGE:
        return f"{verb} Exchange group: {item.display_name} [{item.group_id}]"
    return f"{verb} group: {item.display_name} [{item.group_id}]"


def dedupe_targets(
    targets: tuple[GroupMembershipManagementTarget, ...],
) -> tuple[GroupMembershipManagementTarget, ...]:
    seen: set[str] = set()
    unique: list[GroupMembershipManagementTarget] = []
    for target in targets:
        key = target.object_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(target)
    return tuple(unique)

