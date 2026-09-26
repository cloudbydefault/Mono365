"""Advanced v0.8 offboarding Graph discovery."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import GraphNotFoundError


def discover_manager(
    client: GraphClient,
    object_id: str,
) -> tuple[ManagerInventory | None, bool]:
    path = f"/users/{quote(object_id, safe='')}/manager"
    try:
        payload = client.get(path, capability=GraphCapability.USERS_READ)
    except GraphNotFoundError:
        return ManagerInventory(has_manager=False), True
    except Exception:
        return None, False
    if not isinstance(payload, dict):
        return None, False
    manager_id = payload.get("id")
    if not isinstance(manager_id, str) or not manager_id:
        return ManagerInventory(has_manager=False), True
    return (
        ManagerInventory(
            has_manager=True,
            object_id=manager_id,
            display_name=_text(payload.get("displayName")),
            user_principal_name=_text(payload.get("userPrincipalName")),
        ),
        True,
    )


def discover_enterprise_apps(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[EnterpriseAppAssignmentInventory, ...], bool]:
    path = f"/users/{quote(object_id, safe='')}/appRoleAssignments"
    try:
        rows, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
        )
    except Exception:
        return (), False
    items: list[EnterpriseAppAssignmentInventory] = []
    for row in rows:
        assignment_id = row.get("id")
        resource_id = row.get("resourceId")
        if not isinstance(assignment_id, str) or not assignment_id:
            continue
        resource_id_str = resource_id if isinstance(resource_id, str) else ""
        display = _text(row.get("resourceDisplayName")) or resource_id_str or assignment_id
        app_role = row.get("appRoleId")
        items.append(
            EnterpriseAppAssignmentInventory(
                assignment_id=assignment_id,
                resource_id=resource_id_str,
                display_name=display,
                app_role_id=app_role if isinstance(app_role, str) else None,
            )
        )
    return tuple(items), complete


def discover_access_packages(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[AccessPackageAssignmentInventory, ...], bool]:
    path = "/identityGovernance/entitlementManagement/assignments"
    params = {
        "$filter": f"target/objectId eq '{object_id}' and state eq 'delivered'",
        "$expand": "target,accessPackage",
    }
    try:
        rows, complete = _fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        )
    except Exception:
        return (), False
    items: list[AccessPackageAssignmentInventory] = []
    for row in rows:
        assignment_id = row.get("id")
        if not isinstance(assignment_id, str) or not assignment_id:
            continue
        package = row.get("accessPackage")
        package_id = ""
        display = assignment_id
        if isinstance(package, dict):
            package_id = _text(package.get("id")) or ""
            display = _text(package.get("displayName")) or package_id or assignment_id
        state = _text(row.get("state")) or "delivered"
        status = _text(row.get("status"))
        items.append(
            AccessPackageAssignmentInventory(
                assignment_id=assignment_id,
                access_package_id=package_id,
                display_name=display,
                state=state,
                status=status,
            )
        )
    return tuple(items), complete


def discover_direct_directory_roles(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[DirectoryRoleAssignmentInventory, ...], bool]:
    filter_value = f"principalId eq '{object_id}'"
    path = (
        "/roleManagement/directory/roleAssignments"
        f"?$filter={quote(filter_value, safe='')}"
    )
    try:
        rows, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        )
    except Exception:
        return (), False
    items: list[DirectoryRoleAssignmentInventory] = []
    role_name_cache: dict[str, str] = {}
    for row in rows:
        assignment_id = row.get("id")
        role_def = row.get("roleDefinitionId")
        if not isinstance(assignment_id, str) or not assignment_id:
            continue
        role_id = role_def if isinstance(role_def, str) else ""
        display = (
            resolve_role_definition_name(client, role_id, role_name_cache)
            if role_id
            else assignment_id
        )
        items.append(
            DirectoryRoleAssignmentInventory(
                assignment_id=assignment_id,
                role_definition_id=role_id,
                display_name=display,
                directory_scope_id=_text(row.get("directoryScopeId")),
                app_scope_id=_text(row.get("appScopeId")),
            )
        )
    return tuple(items), complete


def discover_eligible_directory_roles(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[EligibleRoleAssignmentInventory, ...], bool]:
    filter_value = f"principalId eq '{object_id}'"
    path = (
        "/roleManagement/directory/roleEligibilitySchedules"
        f"?$filter={quote(filter_value, safe='')}"
    )
    try:
        rows, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.ROLE_ELIGIBILITY_READ,
        )
    except Exception:
        return (), False
    items: list[EligibleRoleAssignmentInventory] = []
    role_name_cache: dict[str, str] = {}
    for row in rows:
        schedule_id = row.get("id")
        role_def = row.get("roleDefinitionId")
        if not isinstance(schedule_id, str) or not schedule_id:
            continue
        role_id = role_def if isinstance(role_def, str) else ""
        display = (
            resolve_role_definition_name(client, role_id, role_name_cache)
            if role_id
            else schedule_id
        )
        items.append(
            EligibleRoleAssignmentInventory(
                schedule_id=schedule_id,
                role_definition_id=role_id,
                display_name=display,
                directory_scope_id=_text(row.get("directoryScopeId")),
                app_scope_id=_text(row.get("appScopeId")),
            )
        )
    return tuple(items), complete


def resolve_role_definition_name(
    client: GraphClient,
    role_definition_id: str,
    cache: dict[str, str],
) -> str:
    if role_definition_id in cache:
        return cache[role_definition_id]
    path = (
        f"/roleManagement/directory/roleDefinitions/"
        f"{quote(role_definition_id, safe='')}"
    )
    try:
        payload = client.get(
            path,
            capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        )
    except Exception:
        cache[role_definition_id] = role_definition_id
        return role_definition_id
    display = _text(payload.get("displayName")) if isinstance(payload, dict) else None
    name = display or role_definition_id
    cache[role_definition_id] = name
    return name


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _fetch_collection_pages_with_params(
    client: GraphClient,
    path: str,
    *,
    params: dict[str, str],
    capability: GraphCapability,
) -> tuple[tuple[dict[str, object], ...], bool]:
    query = "&".join(f"{key}={quote(value, safe='')}" for key, value in params.items())
    return fetch_collection_pages(
        client,
        f"{path}?{query}",
        capability=capability,
    )
