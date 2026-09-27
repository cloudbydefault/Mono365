"""Frozen direct group cleanup scope (Graph, Exchange, role-assignable)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import (
    GroupMembershipInventory,
    OffboardingInventory,
)
from mono365.graph.capabilities import GraphCapability

_ROLE_ASSIGNABLE_PRIVILEGED_CAPABILITIES = frozenset(
    {
        GraphCapability.GROUP_MEMBERS_READWRITE,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
    }
)


class GroupRemovalKind(str, Enum):
    STANDARD = "standard"
    EXCHANGE = "exchange"
    ROLE_ASSIGNABLE = "role_assignable"


def role_assignable_cleanup_available(
    granted: frozenset[GraphCapability],
) -> bool:
    return _ROLE_ASSIGNABLE_PRIVILEGED_CAPABILITIES.issubset(granted)


@dataclass(frozen=True, slots=True)
class FrozenGroupRemoval:
    user_object_id: str
    group_id: str
    group_display_name: str
    kind: GroupRemovalKind
    primary_smtp_address: str | None = None
    exchange_identity: str | None = None
    target_upn: str | None = None
    tenant_id: str | None = None

    @property
    def privileged(self) -> bool:
        return self.kind is GroupRemovalKind.ROLE_ASSIGNABLE


@dataclass(frozen=True, slots=True)
class GroupExecutionScope:
    removals: tuple[FrozenGroupRemoval, ...]
    role_assignable_privileged_available: bool
    exchange_cleanup_available: bool
    frozen_tenant_id: str | None = None

    def removals_for_user(self, user_object_id: str) -> tuple[FrozenGroupRemoval, ...]:
        key = user_object_id.casefold()
        return tuple(
            item
            for item in self.removals
            if item.user_object_id.casefold() == key
        )

    def removals_for_user_kind(
        self,
        user_object_id: str,
        kind: GroupRemovalKind,
    ) -> tuple[FrozenGroupRemoval, ...]:
        return tuple(
            item
            for item in self.removals_for_user(user_object_id)
            if item.kind is kind
        )


def build_group_execution_scope(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
    *,
    exchange_cleanup_available: bool = False,
    frozen_tenant_id: str | None = None,
) -> GroupExecutionScope:
    privileged_available = role_assignable_cleanup_available(granted)
    if not options.remove_direct_groups:
        return GroupExecutionScope(
            removals=(),
            role_assignable_privileged_available=privileged_available,
            exchange_cleanup_available=exchange_cleanup_available,
            frozen_tenant_id=frozen_tenant_id,
        )
    removals: list[FrozenGroupRemoval] = []
    for user in inventory.users:
        for group in user.standard_removable_groups:
            removals.append(
                FrozenGroupRemoval(
                    user_object_id=user.object_id,
                    group_id=group.group_id,
                    group_display_name=group.display_name,
                    kind=GroupRemovalKind.STANDARD,
                    target_upn=user.user_principal_name,
                    tenant_id=frozen_tenant_id,
                )
            )
        if exchange_cleanup_available:
            for group in user.exchange_verified_groups:
                removals.append(
                    FrozenGroupRemoval(
                        user_object_id=user.object_id,
                        group_id=group.group_id,
                        group_display_name=group.display_name,
                        kind=GroupRemovalKind.EXCHANGE,
                        primary_smtp_address=group.exchange_primary_smtp,
                        exchange_identity=group.exchange_canonical_identity,
                        target_upn=user.user_principal_name,
                        tenant_id=frozen_tenant_id,
                    )
                )
        if privileged_available:
            for group in user.role_assignable_groups:
                removals.append(
                    FrozenGroupRemoval(
                        user_object_id=user.object_id,
                        group_id=group.group_id,
                        group_display_name=group.display_name,
                        kind=GroupRemovalKind.ROLE_ASSIGNABLE,
                        target_upn=user.user_principal_name,
                        tenant_id=frozen_tenant_id,
                    )
                )
    return GroupExecutionScope(
        removals=tuple(removals),
        role_assignable_privileged_available=privileged_available,
        exchange_cleanup_available=exchange_cleanup_available,
        frozen_tenant_id=frozen_tenant_id,
    )


def attach_group_execution_scope(
    inventory: OffboardingInventory,
    options: OffboardingOptions,
    granted: frozenset[GraphCapability],
    *,
    exchange_cleanup_available: bool = False,
    frozen_tenant_id: str | None = None,
) -> OffboardingInventory:
    scope = build_group_execution_scope(
        options,
        inventory,
        granted,
        exchange_cleanup_available=exchange_cleanup_available,
        frozen_tenant_id=frozen_tenant_id,
    )
    return OffboardingInventory(
        users=inventory.users,
        group_execution_scope=scope,
    )


def resolve_group_execution_scope(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability] | None,
) -> GroupExecutionScope:
    if inventory.group_execution_scope is not None:
        return inventory.group_execution_scope
    return build_group_execution_scope(
        options,
        inventory,
        granted or frozenset(),
    )


def inventory_group_totals(
    inventory: OffboardingInventory,
    *,
    exchange_cleanup_available: bool = False,
) -> tuple[int, int, int, int]:
    standard = sum(user.standard_removable_group_count for user in inventory.users)
    role_assignable = sum(user.role_assignable_group_count for user in inventory.users)
    exchange_candidates = sum(
        user.exchange_candidate_group_count for user in inventory.users
    )
    exchange_verified = sum(
        user.exchange_verified_group_count for user in inventory.users
    )
    exchange = exchange_verified if exchange_cleanup_available else exchange_candidates
    preserved = sum(
        user.non_removable_protected_group_count for user in inventory.users
    )
    if exchange_cleanup_available:
        exchange = exchange_verified
    return standard, exchange, role_assignable, preserved


def targeted_group_totals(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability] | None,
) -> tuple[int, int, int, int, int]:
    """standard_remove, exchange_remove, role_remove, role_preserved, other_preserved."""
    exchange_cleanup_available = bool(
        inventory.group_execution_scope
        and inventory.group_execution_scope.exchange_cleanup_available
    )
    standard, _exchange_display, role_assignable, preserved = inventory_group_totals(
        inventory,
        exchange_cleanup_available=exchange_cleanup_available,
    )
    all_exchange_candidates = sum(
        user.exchange_candidate_group_count for user in inventory.users
    )
    if not options.remove_direct_groups:
        return 0, 0, 0, role_assignable, preserved + all_exchange_candidates
    scope = resolve_group_execution_scope(options, inventory, granted)
    role_remove = sum(
        1 for item in scope.removals if item.kind is GroupRemovalKind.ROLE_ASSIGNABLE
    )
    standard_remove = sum(
        1 for item in scope.removals if item.kind is GroupRemovalKind.STANDARD
    )
    exchange_remove = sum(
        1 for item in scope.removals if item.kind is GroupRemovalKind.EXCHANGE
    )
    role_preserved = role_assignable - role_remove
    exchange_preserved = all_exchange_candidates - exchange_remove
    return (
        standard_remove,
        exchange_remove,
        role_remove,
        role_preserved,
        preserved + exchange_preserved,
    )


def group_cleanup_actionable(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
    *,
    exchange_cleanup_available: bool = False,
) -> bool:
    standard, exchange, role_assignable, _ = inventory_group_totals(
        inventory, exchange_cleanup_available=exchange_cleanup_available
    )
    if standard > 0:
        return True
    if exchange_cleanup_available and exchange > 0:
        return True
    if role_assignable > 0 and role_assignable_cleanup_available(granted):
        return True
    return False


def format_group_checkbox_counts(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
    *,
    exchange_cleanup_available: bool = False,
) -> str:
    standard, exchange, role_assignable, preserved = inventory_group_totals(
        inventory, exchange_cleanup_available=exchange_cleanup_available
    )
    parts: list[str] = []
    if standard:
        parts.append(f"{standard} standard")
    exchange_candidates = sum(
        user.exchange_candidate_group_count for user in inventory.users
    )
    exchange_verified = sum(user.exchange_verified_group_count for user in inventory.users)
    if exchange_candidates:
        if not exchange_cleanup_available:
            parts.append(f"{exchange_candidates} Exchange unavailable")
        else:
            if exchange_verified:
                parts.append(f"{exchange_verified} Exchange")
            unverified = exchange_candidates - exchange_verified
            if unverified:
                parts.append(f"{unverified} Exchange preserved")
    if role_assignable:
        if role_assignable_cleanup_available(granted):
            parts.append(f"{role_assignable} role-assignable")
        else:
            parts.append(f"{role_assignable} role-assignable unavailable")
    if preserved:
        parts.append(f"{preserved} preserved")
    if not parts:
        return "0 memberships"
    return " · ".join(parts)


def format_role_assignable_helper_copy(inventory: OffboardingInventory) -> str | None:
    count = sum(user.role_assignable_group_count for user in inventory.users)
    if count <= 0:
        return None
    noun = "membership" if count == 1 else "memberships"
    return (
        f"Includes {count} role-assignable group {noun}. Removing "
        "it requires privileged role-management access."
    )


def format_exchange_helper_copy(
    inventory: OffboardingInventory,
    *,
    exchange_connected: bool,
) -> str | None:
    count = sum(user.exchange_candidate_group_count for user in inventory.users)
    if count <= 0 or exchange_connected:
        return None
    noun = "membership" if count == 1 else "memberships"
    return (
        f"{count} Exchange-managed {noun} remain"
        f"{'' if count == 1 else ''}. Connect Exchange Online in Settings to "
        "include it in cleanup."
    )


def group_tab_action_label(
    group: GroupMembershipInventory,
    granted: frozenset[GraphCapability],
    *,
    exchange_connected: bool,
) -> str:
    if group.is_role_assignable:
        if role_assignable_cleanup_available(granted):
            return "Remove if selected · privileged"
        return "Preserve · privileged access unavailable"
    if group.exchange_managed:
        if not exchange_connected:
            return "Preserve · Exchange connection required"
        if group.exchange_verified:
            return "Remove if selected · Exchange"
        if group.exchange_verification_error:
            return "Preserve · Exchange verification failed"
        return "Preserve · Exchange verification failed"
    if group.action.value == "removable":
        return "Remove if selected"
    if group.protection_reason and "on-premises" in group.protection_reason.lower():
        return "Preserve · On-premises managed"
    return "Preserve"


ROLE_ASSIGNABLE_GROUP_CONFIRMATION_WARNING = (
    "Role-assignable group cleanup can revoke one or more Microsoft Entra roles "
    "inherited through those groups."
)

EXCHANGE_GROUP_CONFIRMATION_WARNING = (
    "Exchange-managed membership cleanup changes Distribution Group or "
    "mail-enabled security-group membership in Exchange Online."
)
