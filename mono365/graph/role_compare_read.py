"""Graph readers for Compare Entra Roles (current PIM eligibility instances)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.offboarding_advanced_read import (
    _format_graph_discovery_error,
    resolve_role_definition_name,
)

logger = logging.getLogger(__name__)

_CURRENT_PIM_PERMISSION = (
    "Microsoft Graph denied PIM eligibility discovery. The delegated permission "
    "or signed-in administrator role may not permit role eligibility access."
)
_CURRENT_PIM_NETWORK = (
    "Microsoft Graph could not be reached while discovering current PIM "
    "eligibility."
)
_CURRENT_PIM_NO_TOKEN = (
    "Role eligibility permission is not available in the current Mono365 session. "
    "Sign out and reconnect after granting role eligibility permissions."
)
_CURRENT_PIM_UNEXPECTED = (
    "Current PIM eligibility discovery failed due to an unexpected error."
)
_MISSING_ROLE_DEFINITION = (
    "Current PIM eligibility returned an instance without a role definition ID."
)
_UNKNOWN_MEMBER_TYPE = (
    "Current PIM eligibility returned an unexpected member type."
)

_DIRECT_MEMBER_TYPES = frozenset({"direct"})
_INDIRECT_MEMBER_TYPES = frozenset({"group", "inherited"})


@dataclass(frozen=True, slots=True)
class CurrentEligibleRoleInstanceInventory:
    instance_id: str
    role_definition_id: str
    display_name: str
    directory_scope_id: str | None = None
    app_scope_id: str | None = None
    member_type: str | None = None
    start_date_time: str | None = None
    end_date_time: str | None = None
    role_eligibility_schedule_id: str | None = None


def fetch_role_eligibility_schedule_instance_pages(
    client: GraphClient,
    path: str,
) -> tuple[tuple[dict[str, object], ...], bool]:
    """List PIM eligibility schedule instances; READ→READWRITE only on token failure."""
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


def discover_current_eligible_directory_roles(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[CurrentEligibleRoleInstanceInventory, ...], bool, str | None]:
    filter_value = f"principalId eq '{object_id}'"
    path = (
        "/roleManagement/directory/roleEligibilityScheduleInstances"
        f"?$filter={quote(filter_value, safe='')}"
    )
    try:
        rows, pages_complete = fetch_role_eligibility_schedule_instance_pages(
            client,
            path,
        )
    except GraphNotConnectedError:
        return (), False, _CURRENT_PIM_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_graph_discovery_error(
            _CURRENT_PIM_PERMISSION,
            error.details.request_id,
        )
    except GraphNetworkError:
        return (), False, _CURRENT_PIM_NETWORK
    except GraphRequestError as error:
        return (), False, _format_graph_discovery_error(
            error.details.message,
            error.details.request_id,
        )
    except Exception:
        logger.exception("Unexpected current PIM eligibility discovery failure")
        return (), False, _CURRENT_PIM_UNEXPECTED

    items: list[CurrentEligibleRoleInstanceInventory] = []
    role_name_cache: dict[str, str] = {}
    row_complete = True
    for row in rows:
        member_type = row.get("memberType")
        if member_type is not None:
            normalized = _normalize_member_type(member_type)
            if normalized is None:
                return (), False, _UNKNOWN_MEMBER_TYPE
            if normalized in _INDIRECT_MEMBER_TYPES:
                continue
            if normalized not in _DIRECT_MEMBER_TYPES:
                return (), False, _UNKNOWN_MEMBER_TYPE

        instance_id = row.get("id")
        role_def = row.get("roleDefinitionId")
        if not isinstance(instance_id, str) or not instance_id:
            row_complete = False
            continue
        if not isinstance(role_def, str) or not role_def.strip():
            return (), False, _MISSING_ROLE_DEFINITION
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
            CurrentEligibleRoleInstanceInventory(
                instance_id=instance_id,
                role_definition_id=role_def,
                display_name=display,
                directory_scope_id=directory_scope_id,
                app_scope_id=app_scope_id,
                member_type=_text(member_type) if member_type is not None else None,
                start_date_time=_text(row.get("startDateTime")),
                end_date_time=_text(row.get("endDateTime")),
                role_eligibility_schedule_id=_text(
                    row.get("roleEligibilityScheduleId")
                ),
            )
        )
    return tuple(items), pages_complete and row_complete, None


def _normalize_member_type(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text.casefold()


def _text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None
