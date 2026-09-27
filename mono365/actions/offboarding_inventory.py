"""Typed live offboarding discovery models (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mono365.actions.offboarding_group_scope import GroupExecutionScope

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    AppAssignmentSource,
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)


class GroupMembershipAction(str, Enum):
    REMOVABLE = "removable"
    PROTECTED = "protected"


class ExchangeGroupKind(str, Enum):
    NONE = "none"
    DISTRIBUTION = "distribution"
    MAIL_ENABLED_SECURITY = "mail_enabled_security"


@dataclass(frozen=True, slots=True)
class GroupMembershipInventory:
    group_id: str
    display_name: str
    action: GroupMembershipAction
    protection_reason: str | None = None
    status_label: str = ""
    is_role_assignable: bool = False
    exchange_managed: bool = False
    exchange_group_kind: ExchangeGroupKind = ExchangeGroupKind.NONE
    exchange_primary_smtp: str | None = None
    exchange_verified: bool = False
    exchange_verification_error: str | None = None
    exchange_canonical_identity: str | None = None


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
    groups_membership_complete: bool = True
    groups_metadata_complete: bool = True
    licenses_discovery_complete: bool = True
    live_refresh_complete: bool = True
    manager: ManagerInventory | None = None
    manager_discovery_complete: bool = True
    enterprise_apps: tuple[EnterpriseAppAssignmentInventory, ...] = ()
    enterprise_apps_discovery_complete: bool = True
    access_packages: tuple[AccessPackageAssignmentInventory, ...] = ()
    access_packages_discovery_complete: bool = True
    access_packages_discovery_error: str | None = None
    direct_directory_roles: tuple[DirectoryRoleAssignmentInventory, ...] = ()
    direct_roles_discovery_complete: bool = True
    direct_roles_discovery_error: str | None = None
    eligible_directory_roles: tuple[EligibleRoleAssignmentInventory, ...] = ()
    eligible_roles_discovery_complete: bool = True
    eligible_roles_discovery_error: str | None = None

    @property
    def groups_discovery_complete(self) -> bool:
        return self.groups_membership_complete and self.groups_metadata_complete

    @property
    def standard_removable_groups(self) -> tuple[GroupMembershipInventory, ...]:
        return tuple(
            item
            for item in self.groups
            if item.action is GroupMembershipAction.REMOVABLE and not item.is_role_assignable
        )

    @property
    def role_assignable_groups(self) -> tuple[GroupMembershipInventory, ...]:
        return tuple(item for item in self.groups if item.is_role_assignable)

    @property
    def exchange_candidate_groups(self) -> tuple[GroupMembershipInventory, ...]:
        return tuple(item for item in self.groups if item.exchange_managed)

    @property
    def exchange_verified_groups(self) -> tuple[GroupMembershipInventory, ...]:
        return tuple(
            item
            for item in self.groups
            if item.exchange_managed and item.exchange_verified
        )

    @property
    def non_removable_protected_groups(self) -> tuple[GroupMembershipInventory, ...]:
        return tuple(
            item
            for item in self.groups
            if item.action is GroupMembershipAction.PROTECTED
            and not item.is_role_assignable
            and not item.exchange_managed
        )

    @property
    def standard_removable_group_count(self) -> int:
        return len(self.standard_removable_groups)

    @property
    def role_assignable_group_count(self) -> int:
        return len(self.role_assignable_groups)

    @property
    def non_removable_protected_group_count(self) -> int:
        return len(self.non_removable_protected_groups)

    @property
    def exchange_candidate_group_count(self) -> int:
        return len(self.exchange_candidate_groups)

    @property
    def exchange_verified_group_count(self) -> int:
        return len(self.exchange_verified_groups)

    @property
    def removable_group_count(self) -> int:
        return self.standard_removable_group_count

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

    @property
    def direct_enterprise_apps(self) -> tuple[EnterpriseAppAssignmentInventory, ...]:
        return tuple(item for item in self.enterprise_apps if item.is_direct)

    @property
    def inherited_enterprise_apps(self) -> tuple[EnterpriseAppAssignmentInventory, ...]:
        return tuple(item for item in self.enterprise_apps if item.is_group_inherited)

    @property
    def direct_enterprise_app_count(self) -> int:
        return len(self.direct_enterprise_apps)

    @property
    def inherited_enterprise_app_count(self) -> int:
        return len(self.inherited_enterprise_apps)


@dataclass(frozen=True, slots=True)
class OffboardingInventory:
    users: tuple[OffboardingUserInventory, ...]
    group_execution_scope: GroupExecutionScope | None = None

    def groups_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(
            user.groups_membership_complete and user.groups_metadata_complete
            for user in self.users
        )

    def licenses_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(user.licenses_discovery_complete for user in self.users)

    def manager_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(user.manager_discovery_complete for user in self.users)

    def enterprise_apps_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(user.enterprise_apps_discovery_complete for user in self.users)

    def access_packages_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(user.access_packages_discovery_complete for user in self.users)

    def access_packages_discovery_failure_reason(self) -> str | None:
        for user in self.users:
            if not user.access_packages_discovery_complete and user.access_packages_discovery_error:
                return user.access_packages_discovery_error
        return None

    def direct_roles_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(user.direct_roles_discovery_complete for user in self.users)

    def direct_roles_discovery_failure_reason(self) -> str | None:
        for user in self.users:
            if not user.direct_roles_discovery_complete and user.direct_roles_discovery_error:
                return user.direct_roles_discovery_error
        return None

    def eligible_roles_cleanup_allowed(self) -> bool:
        if not self.users:
            return False
        return all(user.eligible_roles_discovery_complete for user in self.users)

    def eligible_roles_discovery_failure_reason(self) -> str | None:
        for user in self.users:
            if (
                not user.eligible_roles_discovery_complete
                and user.eligible_roles_discovery_error
            ):
                return user.eligible_roles_discovery_error
        return None

    @property
    def live_refresh_complete(self) -> bool:
        if not self.users:
            return False
        return all(user.live_refresh_complete for user in self.users)

    def for_user(self, object_id: str) -> OffboardingUserInventory | None:
        for item in self.users:
            if item.object_id.casefold() == object_id.casefold():
                return item
        return None
