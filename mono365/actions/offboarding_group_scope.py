"""Frozen direct group cleanup scope (standard vs role-assignable)."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import (
    GroupMembershipInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.graph.capabilities import GraphCapability

_ROLE_ASSIGNABLE_PRIVILEGED_CAPABILITIES = frozenset(
    {
        GraphCapability.GROUP_MEMBERS_READWRITE,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
    }
)


def role_assignable_cleanup_available(
    granted: frozenset[GraphCapability],
) -> bool:
    return _ROLE_ASSIGNABLE_PRIVILEGED_CAPABILITIES.issubset(granted)


@dataclass(frozen=True, slots=True)
class FrozenGroupRemoval:
    user_object_id: str
    group_id: str
    group_display_name: str
    privileged: bool


@dataclass(frozen=True, slots=True)
class GroupExecutionScope:
    removals: tuple[FrozenGroupRemoval, ...]
    role_assignable_privileged_available: bool

    def removals_for_user(self, user_object_id: str) -> tuple[FrozenGroupRemoval, ...]:
        key = user_object_id.casefold()
        return tuple(
            item
            for item in self.removals
            if item.user_object_id.casefold() == key
        )


def build_group_execution_scope(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> GroupExecutionScope:
    privileged_available = role_assignable_cleanup_available(granted)
    if not options.remove_direct_groups:
        return GroupExecutionScope(
            removals=(),
            role_assignable_privileged_available=privileged_available,
        )
    removals: list[FrozenGroupRemoval] = []
    for user in inventory.users:
        for group in user.standard_removable_groups:
            removals.append(
                FrozenGroupRemoval(
                    user_object_id=user.object_id,
                    group_id=group.group_id,
                    group_display_name=group.display_name,
                    privileged=False,
                )
            )
        if privileged_available:
            for group in user.role_assignable_groups:
                removals.append(
                    FrozenGroupRemoval(
                        user_object_id=user.object_id,
                        group_id=group.group_id,
                        group_display_name=group.display_name,
                        privileged=True,
                    )
                )
    return GroupExecutionScope(
        removals=tuple(removals),
        role_assignable_privileged_available=privileged_available,
    )


def attach_group_execution_scope(
    inventory: OffboardingInventory,
    options: OffboardingOptions,
    granted: frozenset[GraphCapability],
) -> OffboardingInventory:
    scope = build_group_execution_scope(options, inventory, granted)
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
) -> tuple[int, int, int]:
    standard = sum(user.standard_removable_group_count for user in inventory.users)
    role_assignable = sum(user.role_assignable_group_count for user in inventory.users)
    preserved = sum(
        user.non_removable_protected_group_count for user in inventory.users
    )
    return standard, role_assignable, preserved


def targeted_group_totals(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability] | None,
) -> tuple[int, int, int, int]:
    """Returns standard_remove, role_remove, role_preserved, other_preserved."""
    standard, role_assignable, preserved = inventory_group_totals(inventory)
    if not options.remove_direct_groups:
        return 0, 0, role_assignable, preserved
    scope = resolve_group_execution_scope(options, inventory, granted)
    role_remove = sum(1 for item in scope.removals if item.privileged)
    standard_remove = sum(1 for item in scope.removals if not item.privileged)
    role_preserved = role_assignable - role_remove
    return standard_remove, role_remove, role_preserved, preserved


def group_cleanup_actionable(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> bool:
    standard, role_assignable, _ = inventory_group_totals(inventory)
    if standard > 0:
        return True
    if role_assignable > 0 and role_assignable_cleanup_available(granted):
        return True
    return False


def format_group_checkbox_counts(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> str:
    standard, role_assignable, preserved = inventory_group_totals(inventory)
    parts: list[str] = []
    if standard:
        parts.append(f"{standard} standard")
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


def group_tab_action_label(
    group: GroupMembershipInventory,
    granted: frozenset[GraphCapability],
) -> str:
    if group.is_role_assignable:
        if role_assignable_cleanup_available(granted):
            return "Remove if selected · privileged"
        return "Preserve · privileged access unavailable"
    if group.action.value == "removable":
        return "Remove if selected"
    return "Preserve"


ROLE_ASSIGNABLE_GROUP_CONFIRMATION_WARNING = (
    "Role-assignable group cleanup can revoke one or more Microsoft Entra roles "
    "inherited through those groups."
)
