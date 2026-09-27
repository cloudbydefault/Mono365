"""Advanced v0.8 offboarding Graph discovery."""

from __future__ import annotations

import logging
from urllib.parse import quote

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    AppAssignmentSource,
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)

logger = logging.getLogger(__name__)

_DELIVERED_FILTER_VALUE = "Delivered"
_DELIVERED_CANONICAL = "delivered"

_PACKAGE_DISCOVERY_PERMISSION = (
    "Microsoft Graph denied Access Package discovery. The delegated permission "
    "or signed-in administrator role may not permit Entitlement Management "
    "assignment access."
)
_PACKAGE_DISCOVERY_NETWORK = (
    "Microsoft Graph could not be reached while discovering Access Package "
    "assignments."
)
_PACKAGE_DISCOVERY_UNEXPECTED = (
    "Access Package discovery failed due to an unexpected error."
)
_PACKAGE_DISCOVERY_NO_TOKEN = (
    "Access Package discovery permission is not available in the current Mono365 "
    "session. Sign out and reconnect after granting Entitlement Management "
    "permissions."
)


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
        return None, False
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
    path = f"/users/{quote(object_id, safe='')}/appRoleAssignments?$count=true"
    try:
        rows, pages_complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
            consistency_level_eventual=True,
        )
    except Exception:
        return (), False
    items: list[EnterpriseAppAssignmentInventory] = []
    row_complete = True
    user_key = object_id.casefold()
    for row in rows:
        assignment_id = row.get("id")
        principal_id = row.get("principalId")
        if not isinstance(assignment_id, str) or not assignment_id:
            row_complete = False
            continue
        if not isinstance(principal_id, str) or not principal_id:
            row_complete = False
            continue
        resource_id = row.get("resourceId")
        resource_id_str = resource_id if isinstance(resource_id, str) else ""
        display = _text(row.get("resourceDisplayName")) or resource_id_str or assignment_id
        app_role = row.get("appRoleId")
        if principal_id.casefold() == user_key:
            source = AppAssignmentSource.DIRECT
            group_id = None
        else:
            source = AppAssignmentSource.GROUP_INHERITED
            group_id = principal_id
        items.append(
            EnterpriseAppAssignmentInventory(
                assignment_id=assignment_id,
                resource_id=resource_id_str,
                display_name=display,
                principal_id=principal_id,
                assignment_source=source,
                app_role_id=app_role if isinstance(app_role, str) else None,
                assigned_by_group_id=group_id,
            )
        )
    return tuple(items), pages_complete and row_complete


def discover_access_packages(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[AccessPackageAssignmentInventory, ...], bool, str | None]:
    path = "/identityGovernance/entitlementManagement/assignments"
    params = {
        "$filter": (
            f"target/objectId eq '{object_id}' and state eq '{_DELIVERED_FILTER_VALUE}'"
        ),
        "$expand": "target,accessPackage",
    }
    try:
        rows, pages_complete = fetch_access_package_assignment_pages(
            client,
            path,
            params,
        )
    except GraphNotConnectedError:
        return (), False, _PACKAGE_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_package_discovery_error(
            _PACKAGE_DISCOVERY_PERMISSION,
            error.details.request_id,
        )
    except GraphNetworkError:
        return (), False, _PACKAGE_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_package_discovery_error(
            error.details.message,
            error.details.request_id,
        )
    except Exception:
        logger.exception("Unexpected Access Package discovery failure")
        return (), False, _PACKAGE_DISCOVERY_UNEXPECTED
    items: list[AccessPackageAssignmentInventory] = []
    row_complete = True
    for row in rows:
        assignment_id = row.get("id")
        if not isinstance(assignment_id, str) or not assignment_id:
            row_complete = False
            continue
        package = row.get("accessPackage")
        package_id = ""
        display = assignment_id
        if isinstance(package, dict):
            package_id = _text(package.get("id")) or ""
            display = _text(package.get("displayName")) or package_id or assignment_id
        state = _canonical_delivered_state(row.get("state"))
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
    return tuple(items), pages_complete and row_complete, None


def _canonical_delivered_state(value: object) -> str:
    text = _text(value)
    if text and text.casefold() == _DELIVERED_CANONICAL:
        return _DELIVERED_CANONICAL
    return text or _DELIVERED_CANONICAL


def _format_graph_discovery_error(message: str, request_id: str | None) -> str:
    if request_id:
        return f"{message} (Request ID: {request_id})"
    return message


def _format_package_discovery_error(message: str, request_id: str | None) -> str:
    return _format_graph_discovery_error(message, request_id)


_DIRECT_ROLE_DISCOVERY_PERMISSION = (
    "Microsoft Graph denied directory-role discovery. The delegated permission "
    "or signed-in administrator role may not permit role-assignment access."
)
_DIRECT_ROLE_DISCOVERY_NETWORK = (
    "Microsoft Graph could not be reached while discovering directory role "
    "assignments."
)
_DIRECT_ROLE_DISCOVERY_NO_TOKEN = (
    "Directory role discovery permission is not available in the current Mono365 "
    "session. Sign out and reconnect after granting directory role permissions."
)
_DIRECT_ROLE_DISCOVERY_UNEXPECTED = (
    "Directory role discovery failed due to an unexpected error."
)
_PIM_DISCOVERY_PERMISSION = (
    "Microsoft Graph denied PIM eligibility discovery. The delegated permission "
    "or signed-in administrator role may not permit role eligibility access."
)
_PIM_DISCOVERY_NETWORK = (
    "Microsoft Graph could not be reached while discovering PIM eligibility "
    "schedules."
)
_PIM_DISCOVERY_NO_TOKEN = (
    "Role eligibility permission is not available in the current Mono365 session. "
    "Sign out and reconnect after granting role eligibility permissions."
)
_PIM_DISCOVERY_UNEXPECTED = (
    "PIM eligibility discovery failed due to an unexpected error."
)


def fetch_access_package_assignment_pages(
    client: GraphClient,
    path: str,
    params: dict[str, str],
) -> tuple[tuple[dict[str, object], ...], bool]:
    """List Access Package assignments; fall back READ→READWRITE only on token failure."""
    try:
        return _fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        )
    except GraphNotConnectedError:
        return _fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
        )


def fetch_directory_role_assignment_pages(
    client: GraphClient,
    path: str,
) -> tuple[tuple[dict[str, object], ...], bool]:
    """List directory role assignments; fall back READ→READWRITE only on token failure."""
    try:
        return fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        )
    except GraphNotConnectedError:
        return fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
        )


def fetch_role_eligibility_schedule_pages(
    client: GraphClient,
    path: str,
) -> tuple[tuple[dict[str, object], ...], bool]:
    """List PIM eligibility schedules; fall back READ→READWRITE only on token failure."""
    try:
        return fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.ROLE_ELIGIBILITY_READ,
        )
    except GraphNotConnectedError:
        return fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.ROLE_ELIGIBILITY_READWRITE,
        )


def discover_direct_directory_roles(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[DirectoryRoleAssignmentInventory, ...], bool, str | None]:
    filter_value = f"principalId eq '{object_id}'"
    path = (
        "/roleManagement/directory/roleAssignments"
        f"?$filter={quote(filter_value, safe='')}"
    )
    try:
        rows, pages_complete = fetch_directory_role_assignment_pages(client, path)
    except GraphNotConnectedError:
        return (), False, _DIRECT_ROLE_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_graph_discovery_error(
            _DIRECT_ROLE_DISCOVERY_PERMISSION,
            error.details.request_id,
        )
    except GraphNetworkError:
        return (), False, _DIRECT_ROLE_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_graph_discovery_error(
            error.details.message,
            error.details.request_id,
        )
    except Exception:
        logger.exception("Unexpected directory role discovery failure")
        return (), False, _DIRECT_ROLE_DISCOVERY_UNEXPECTED
    items: list[DirectoryRoleAssignmentInventory] = []
    role_name_cache: dict[str, str] = {}
    row_complete = True
    for row in rows:
        assignment_id = row.get("id")
        if not isinstance(assignment_id, str) or not assignment_id:
            row_complete = False
            continue
        role_def = row.get("roleDefinitionId")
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
    return tuple(items), pages_complete and row_complete, None


def discover_eligible_directory_roles(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[EligibleRoleAssignmentInventory, ...], bool, str | None]:
    filter_value = f"principalId eq '{object_id}'"
    path = (
        "/roleManagement/directory/roleEligibilitySchedules"
        f"?$filter={quote(filter_value, safe='')}"
    )
    try:
        rows, pages_complete = fetch_role_eligibility_schedule_pages(client, path)
    except GraphNotConnectedError:
        return (), False, _PIM_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_graph_discovery_error(
            _PIM_DISCOVERY_PERMISSION,
            error.details.request_id,
        )
    except GraphNetworkError:
        return (), False, _PIM_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_graph_discovery_error(
            error.details.message,
            error.details.request_id,
        )
    except Exception:
        logger.exception("Unexpected PIM eligibility discovery failure")
        return (), False, _PIM_DISCOVERY_UNEXPECTED
    items: list[EligibleRoleAssignmentInventory] = []
    role_name_cache: dict[str, str] = {}
    row_complete = True
    for row in rows:
        schedule_id = row.get("id")
        role_def = row.get("roleDefinitionId")
        if not isinstance(schedule_id, str) or not schedule_id:
            row_complete = False
            continue
        if not isinstance(role_def, str) or not role_def:
            row_complete = False
            continue
        directory_scope_id = _text(row.get("directoryScopeId"))
        app_scope_id = _text(row.get("appScopeId"))
        if not directory_scope_id and not app_scope_id:
            row_complete = False
            continue
        try:
            display = resolve_role_definition_name(client, role_def, role_name_cache)
        except Exception:
            display = role_def
        items.append(
            EligibleRoleAssignmentInventory(
                schedule_id=schedule_id,
                role_definition_id=role_def,
                display_name=display,
                directory_scope_id=directory_scope_id,
                app_scope_id=app_scope_id,
            )
        )
    return tuple(items), pages_complete and row_complete, None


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
        try:
            payload = client.get(
                path,
                capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
            )
        except GraphNotConnectedError:
            payload = client.get(
                path,
                capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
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
