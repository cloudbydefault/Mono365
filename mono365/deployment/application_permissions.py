"""Microsoft Graph application permissions for Teams Chat Export."""

from __future__ import annotations

from mono365.deployment.models import (
    AppRoleAssignment,
    GraphAppRoleMapping,
    InspectedApplication,
    ResourceAccessEntry,
    ResourceAccessItem,
)
from mono365.deployment.permission_catalog import MICROSOFT_GRAPH_APP_ID

CHAT_READ_ALL_APP_ROLE_VALUE = "Chat.Read.All"
CHAT_READ_ALL_APP_ROLE_ID = "7e243593-f859-4db4-b757-a76cb1d3fc6f"

TEAMS_EXPORT_APP_ROLES = (CHAT_READ_ALL_APP_ROLE_VALUE,)

TEAMS_EXPORT_APPLICATION_ACCESS_NOTE = (
    "Chat.Read.All is an application permission that grants tenant-wide read access "
    "to Teams chats. Channel message retrieval requires separate Graph permissions "
    "and is outside Mono365 Teams Chat Export. Use a dedicated confidential app "
    "registration, not the Mono365 public desktop client."
)


def desired_teams_export_app_roles() -> tuple[str, ...]:
    return TEAMS_EXPORT_APP_ROLES


def app_role_id_by_value(
    catalog: tuple[GraphAppRoleMapping, ...],
) -> dict[str, str]:
    return {item.value.casefold(): item.id for item in catalog}


def application_app_role_diff(
    *,
    entries: tuple[ResourceAccessEntry, ...],
    catalog: tuple[GraphAppRoleMapping, ...],
    desired: tuple[str, ...] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (missing_role_values, extra_role_values) for Graph application roles."""

    desired_roles = desired or desired_teams_export_app_roles()
    role_ids = app_role_id_by_value(catalog)
    graph_id = MICROSOFT_GRAPH_APP_ID.casefold()
    present: set[str] = set()
    for entry in entries:
        if entry.resource_app_id.casefold() != graph_id:
            continue
        for access in entry.resource_access:
            if access.type.casefold() != "role":
                continue
            value = _role_value_for_id(access.id, catalog)
            if value:
                present.add(value.casefold())
    missing = tuple(
        role for role in desired_roles if role.casefold() not in present
    )
    extra = tuple(
        sorted(
            value
            for value in (
                _role_value_for_id(access.id, catalog)
                for entry in entries
                if entry.resource_app_id.casefold() == graph_id
                for access in entry.resource_access
                if access.type.casefold() == "role"
            )
            if value and value.casefold() not in {d.casefold() for d in desired_roles}
        )
    )
    return missing, extra


def app_role_consent_diff(
    *,
    assignments: tuple[AppRoleAssignment, ...],
    graph_service_principal_id: str | None,
    catalog: tuple[GraphAppRoleMapping, ...],
    desired: tuple[str, ...] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (missing_consented_roles, extra_consented_roles)."""

    if graph_service_principal_id is None:
        desired_roles = desired or desired_teams_export_app_roles()
        return desired_roles, ()

    desired_roles = desired or desired_teams_export_app_roles()
    id_to_value = {item.id.casefold(): item.value for item in catalog}
    graph_id = graph_service_principal_id.casefold()
    consented: set[str] = set()
    for assignment in assignments:
        if assignment.resource_id.casefold() != graph_id:
            continue
        role_value = id_to_value.get(assignment.app_role_id.casefold())
        if role_value:
            consented.add(role_value.casefold())
    missing = tuple(
        role for role in desired_roles if role.casefold() not in consented
    )
    extra = tuple(
        sorted(
            value
            for value in (
                id_to_value.get(assignment.app_role_id.casefold())
                for assignment in assignments
                if assignment.resource_id.casefold() == graph_id
            )
            if value and value.casefold() not in {d.casefold() for d in desired_roles}
        )
    )
    return missing, extra


def build_add_chat_read_all_resource_access(
    application: InspectedApplication,
    *,
    catalog: tuple[GraphAppRoleMapping, ...],
) -> tuple[ResourceAccessEntry, ...]:
    """Add Chat.Read.All only; preserve every existing permission entry unchanged."""

    role_ids = app_role_id_by_value(catalog)
    chat_role_id = role_ids.get(CHAT_READ_ALL_APP_ROLE_VALUE.casefold())
    if not chat_role_id:
        chat_role_id = CHAT_READ_ALL_APP_ROLE_ID
    graph_key = MICROSOFT_GRAPH_APP_ID.casefold()
    entries = list(application.required_resource_access)
    graph_index: int | None = None
    for index, entry in enumerate(entries):
        if entry.resource_app_id.casefold() == graph_key:
            graph_index = index
            break
    if graph_index is None:
        entries.append(
            ResourceAccessEntry(
                resource_app_id=MICROSOFT_GRAPH_APP_ID,
                resource_access=(ResourceAccessItem(id=chat_role_id, type="Role"),),
            )
        )
        return tuple(entries)
    graph_entry = entries[graph_index]
    for access in graph_entry.resource_access:
        if access.type.casefold() != "role":
            continue
        if access.id.casefold() == chat_role_id.casefold():
            return tuple(entries)
    extended = graph_entry.resource_access + (
        ResourceAccessItem(id=chat_role_id, type="Role"),
    )
    entries[graph_index] = ResourceAccessEntry(
        resource_app_id=graph_entry.resource_app_id,
        resource_access=extended,
    )
    return tuple(entries)


def build_teams_export_required_resource_access(
    application: InspectedApplication | None,
    *,
    catalog: tuple[GraphAppRoleMapping, ...],
) -> tuple[ResourceAccessEntry, ...]:
    """Backward-compatible alias for configure planning."""

    if application is None:
        role_ids = app_role_id_by_value(catalog)
        chat_role_id = role_ids.get(CHAT_READ_ALL_APP_ROLE_VALUE.casefold())
        if not chat_role_id:
            chat_role_id = CHAT_READ_ALL_APP_ROLE_ID
        return (
            ResourceAccessEntry(
                resource_app_id=MICROSOFT_GRAPH_APP_ID,
                resource_access=(ResourceAccessItem(id=chat_role_id, type="Role"),),
            ),
        )
    return build_add_chat_read_all_resource_access(application, catalog=catalog)


def is_chat_read_all_role_id(
    role_id: str,
    *,
    catalog: tuple[GraphAppRoleMapping, ...],
) -> bool:
    expected = app_role_id_by_value(catalog).get(CHAT_READ_ALL_APP_ROLE_VALUE.casefold())
    if expected and role_id.casefold() == expected.casefold():
        return True
    return role_id.casefold() == CHAT_READ_ALL_APP_ROLE_ID.casefold()


def _role_value_for_id(
    role_id: str,
    catalog: tuple[GraphAppRoleMapping, ...],
) -> str | None:
    for item in catalog:
        if item.id.casefold() == role_id.casefold():
            return item.value
    if role_id.casefold() == CHAT_READ_ALL_APP_ROLE_ID.casefold():
        return CHAT_READ_ALL_APP_ROLE_VALUE
    return None