"""Typed live offboarding discovery models (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class GroupMembershipAction(str, Enum):
    REMOVABLE = "removable"
    PROTECTED = "protected"


@dataclass(frozen=True, slots=True)
class GroupMembershipInventory:
    group_id: str
    display_name: str
    action: GroupMembershipAction
    protection_reason: str | None = None
    status_label: str = ""


@dataclass(frozen=True, slots=True)
class LicenseAssignmentInventory:
    sku_id: str
    display_name: str
    assignment: str
    action: str
    assigned_by_group: str | None = None


@dataclass(frozen=True, slots=True)
class OffboardingUserInventory:
    object_id: str
    display_name: str
    user_principal_name: str
    account_enabled: bool | None
    user_type: str | None
    is_external: bool
    groups: tuple[GroupMembershipInventory, ...]
    licenses: tuple[LicenseAssignmentInventory, ...]
    groups_discovery_complete: bool = True
    licenses_discovery_complete: bool = True

    @property
    def removable_group_count(self) -> int:
        return sum(
            1 for item in self.groups if item.action is GroupMembershipAction.REMOVABLE
        )

    @property
    def protected_group_count(self) -> int:
        return sum(
            1 for item in self.groups if item.action is GroupMembershipAction.PROTECTED
        )

    @property
    def direct_license_count(self) -> int:
        return sum(1 for item in self.licenses if item.assignment.casefold() == "direct")

    @property
    def inherited_license_count(self) -> int:
        return sum(
            1 for item in self.licenses if item.assignment.casefold() != "direct"
        )


@dataclass(frozen=True, slots=True)
class OffboardingInventory:
    users: tuple[OffboardingUserInventory, ...]

    def for_user(self, object_id: str) -> OffboardingUserInventory | None:
        for item in self.users:
            if item.object_id.casefold() == object_id.casefold():
                return item
        return None
