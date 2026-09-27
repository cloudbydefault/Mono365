"""Advanced v0.8 offboarding inventory models (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class AppAssignmentSource(str, Enum):
    DIRECT = "direct"
    GROUP_INHERITED = "group_inherited"


@dataclass(frozen=True, slots=True)
class ManagerInventory:
    has_manager: bool
    object_id: str | None = None
    display_name: str | None = None
    user_principal_name: str | None = None


@dataclass(frozen=True, slots=True)
class EnterpriseAppAssignmentInventory:
    assignment_id: str
    resource_id: str
    display_name: str
    principal_id: str
    assignment_source: AppAssignmentSource
    app_role_id: str | None = None
    assigned_by_group_id: str | None = None

    @property
    def is_direct(self) -> bool:
        return self.assignment_source is AppAssignmentSource.DIRECT

    @property
    def is_group_inherited(self) -> bool:
        return self.assignment_source is AppAssignmentSource.GROUP_INHERITED


@dataclass(frozen=True, slots=True)
class AccessPackageAssignmentInventory:
    assignment_id: str
    access_package_id: str
    display_name: str
    state: str
    status: str | None = None


@dataclass(frozen=True, slots=True)
class DirectoryRoleAssignmentInventory:
    assignment_id: str
    role_definition_id: str
    display_name: str
    directory_scope_id: str | None = None
    app_scope_id: str | None = None


@dataclass(frozen=True, slots=True)
class EligibleRoleAssignmentInventory:
    schedule_id: str
    role_definition_id: str
    display_name: str
    directory_scope_id: str | None = None
    app_scope_id: str | None = None
