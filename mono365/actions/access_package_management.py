"""Frozen scope for manage access packages (assign/remove)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.access_package_policy import AccessPackagePolicyKind
from mono365.graph.capabilities import GraphCapability

_BASE_CAPABILITIES = frozenset(
    {
        GraphCapability.USERS_READ,
        GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
    }
)


class AccessPackageChangeKind(str, Enum):
    ASSIGN = "assign"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True)
class AccessPackageAssignItem:
    access_package_id: str
    display_name: str
    assignment_policy_id: str
    policy_display_name: str
    policy_kind: AccessPackagePolicyKind


@dataclass(frozen=True, slots=True)
class AccessPackageRemoveItem:
    access_package_id: str
    display_name: str


@dataclass(frozen=True, slots=True)
class AccessPackageRemoveAssignment:
    object_id: str
    assignment_id: str
    policy_id: str | None
    policy_display_name: str | None


@dataclass(frozen=True, slots=True)
class AccessPackageManagementTarget:
    object_id: str
    display_name: str
    user_principal_name: str


@dataclass(frozen=True, slots=True)
class AccessPackageTargetPreview:
    object_id: str
    display_name: str
    assign_missing: int
    assign_already_assigned: int
    remove_assigned: int
    remove_already_absent: int


@dataclass(frozen=True, slots=True)
class AccessPackageManagementScope:
    tenant_id: str
    targets: tuple[AccessPackageManagementTarget, ...]
    assign_items: tuple[AccessPackageAssignItem, ...]
    remove_items: tuple[AccessPackageRemoveItem, ...]
    remove_assignments_by_user: tuple[tuple[AccessPackageRemoveAssignment, ...], ...]
    target_previews: tuple[AccessPackageTargetPreview, ...] = ()


def capabilities_for_access_package_scope(
    _scope: AccessPackageManagementScope,
) -> frozenset[GraphCapability]:
    return _BASE_CAPABILITIES


def validate_mutual_exclusion(
    assign_package_ids: frozenset[str],
    remove_package_ids: frozenset[str],
) -> None:
    overlap = {value.casefold() for value in assign_package_ids} & {
        value.casefold() for value in remove_package_ids
    }
    if overlap:
        raise ValueError(
            "The same access package cannot be selected for both Assign and Remove."
        )


def requested_change_label(
    change_kind: AccessPackageChangeKind,
    *,
    package_name: str,
    package_id: str,
    policy_name: str | None = None,
    policy_id: str | None = None,
    assignment_id: str | None = None,
) -> str:
    if change_kind is AccessPackageChangeKind.ASSIGN:
        return (
            f"Assign Access Package: {package_name} [{package_id}] "
            f"via {policy_name or 'policy'} [{policy_id or ''}]"
        )
    return (
        f"Remove Access Package: {package_name} [{package_id}] "
        f"assignment [{assignment_id or ''}]"
    )
