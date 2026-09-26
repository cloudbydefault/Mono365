"""Advanced v0.8 offboarding inventory models (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass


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
    app_role_id: str | None = None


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
