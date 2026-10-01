"""Entitlement Management access package read helpers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.entitlement_management_read import (
    DELIVERED_CANONICAL,
    DELIVERED_FILTER_VALUE,
    PACKAGE_DISCOVERY_NETWORK,
    PACKAGE_DISCOVERY_NO_TOKEN,
    PACKAGE_DISCOVERY_PERMISSION,
    PACKAGE_DISCOVERY_UNEXPECTED,
    fetch_entitlement_collection,
)
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)

logger = logging.getLogger(__name__)

_ACCESS_PACKAGES_PATH = "/identityGovernance/entitlementManagement/accessPackages"
_ASSIGNMENT_REQUESTS_PATH = (
    "/identityGovernance/entitlementManagement/assignmentRequests"
)
_ASSIGNMENT_REQUEST_EXPAND = (
    "accessPackage,assignment($expand=target,assignmentPolicy,accessPackage)"
)

_IN_PROGRESS_REQUEST_STATES = frozenset(
    {
        "submitted",
        "pendingapproval",
        "delivering",
        "scheduled",
        "partiallydelivered",
    }
)
_TERMINAL_REQUEST_STATES = frozenset(
    {
        "delivered",
        "deliveryfailed",
        "denied",
        "canceled",
    }
)


@dataclass(frozen=True, slots=True)
class AccessPackageInfo:
    access_package_id: str
    display_name: str
    is_hidden: bool


@dataclass(frozen=True, slots=True)
class AccessPackageParsedPolicy:
    policy_id: str
    display_name: str
    access_package_id: str
    policy_record: dict[str, object]
    expiration_summary: str | None


@dataclass(frozen=True, slots=True)
class AccessPackageCatalogRow:
    package: AccessPackageInfo
    policies: tuple[AccessPackageParsedPolicy, ...]


@dataclass(frozen=True, slots=True)
class AccessPackageAssignmentInfo:
    assignment_id: str
    access_package_id: str
    package_display_name: str
    policy_id: str | None
    policy_display_name: str | None
    state: str


@dataclass(frozen=True, slots=True)
class AccessPackageRequestInfo:
    request_id: str
    state: str
    request_type: str
    target_id: str
    access_package_id: str
    assignment_policy_id: str


def _escape_odata_string(value: str) -> str:
    return value.replace("'", "''")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def normalize_request_state(state: object) -> str:
    return _text(state).casefold()


def request_is_in_progress(state: object) -> bool:
    normalized = normalize_request_state(state)
    return normalized in _IN_PROGRESS_REQUEST_STATES


def request_state_is_unknown(state: object) -> bool:
    normalized = normalize_request_state(state)
    if not normalized:
        return True
    if normalized in _IN_PROGRESS_REQUEST_STATES:
        return False
    if normalized in _TERMINAL_REQUEST_STATES:
        return False
    return True


def parse_catalog_row(row: dict[str, object]) -> AccessPackageCatalogRow | None:
    package_id = _text(row.get("id"))
    if not package_id:
        return None
    from mono365.actions.access_package_policy import policy_expiration_summary

    package = AccessPackageInfo(
        access_package_id=package_id,
        display_name=_text(row.get("displayName")) or package_id,
        is_hidden=bool(row.get("isHidden")),
    )
    policies_raw = row.get("assignmentPolicies")
    if not isinstance(policies_raw, list):
        return AccessPackageCatalogRow(package=package, policies=())
    parsed: list[AccessPackageParsedPolicy] = []
    for policy in policies_raw:
        if not isinstance(policy, dict):
            continue
        policy_id = _text(policy.get("id"))
        if not policy_id:
            continue
        record = dict(policy)
        parsed.append(
            AccessPackageParsedPolicy(
                policy_id=policy_id,
                display_name=_text(policy.get("displayName")) or policy_id,
                access_package_id=package_id,
                policy_record=record,
                expiration_summary=policy_expiration_summary(record),
            )
        )
    return AccessPackageCatalogRow(package=package, policies=tuple(parsed))


def search_access_package_catalog_rows(
    client: GraphClient,
    query: str,
) -> tuple[tuple[AccessPackageCatalogRow, ...], bool]:
    needle = query.strip()
    if not needle:
        return (), True
    escaped = _escape_odata_string(needle)
    params = {
        "$filter": f"contains(displayName,'{escaped}')",
        "$expand": "assignmentPolicies",
        "$top": "50",
    }
    rows, complete = _fetch_access_packages(client, params)
    return _catalog_from_rows(rows), complete


def fetch_all_access_package_catalog_rows(
    client: GraphClient,
) -> tuple[tuple[AccessPackageCatalogRow, ...], bool]:
    params = {"$expand": "assignmentPolicies", "$top": "100"}
    rows, complete = _fetch_access_packages(client, params)
    return _catalog_from_rows(rows), complete


def search_access_packages_by_display_name(
    client: GraphClient,
    query: str,
) -> tuple[tuple[AccessPackageInfo, ...], bool]:
    rows, complete = search_access_package_catalog_rows(client, query)
    return tuple(row.package for row in rows), complete


def list_all_access_packages(
    client: GraphClient,
) -> tuple[tuple[AccessPackageInfo, ...], bool]:
    rows, complete = fetch_all_access_package_catalog_rows(client)
    return tuple(row.package for row in rows), complete


def policies_for_package_row(row: dict[str, object]) -> tuple[AccessPackageParsedPolicy, ...]:
    parsed = parse_catalog_row(row)
    if parsed is None:
        return ()
    return parsed.policies


def _catalog_from_rows(
    rows: tuple[dict[str, object], ...],
) -> tuple[AccessPackageCatalogRow, ...]:
    catalog: list[AccessPackageCatalogRow] = []
    for row in rows:
        parsed = parse_catalog_row(row)
        if parsed is not None:
            catalog.append(parsed)
    return tuple(catalog)


def _fetch_access_packages(
    client: GraphClient,
    params: dict[str, str],
) -> tuple[tuple[dict[str, object], ...], bool]:
    return fetch_entitlement_collection(client, _ACCESS_PACKAGES_PATH, params=params)


def discover_delivered_assignments_for_user(
    client: GraphClient,
    object_id: str,
    *,
    include_assignment_policy: bool = True,
) -> tuple[tuple[AccessPackageAssignmentInfo, ...], bool, str | None]:
    path = "/identityGovernance/entitlementManagement/assignments"
    expand = "target,accessPackage"
    if include_assignment_policy:
        expand = f"{expand},assignmentPolicy"
    params = {
        "$filter": (
            f"target/objectId eq '{object_id}' and state eq '{DELIVERED_FILTER_VALUE}'"
        ),
        "$expand": expand,
    }
    from mono365.graph.offboarding_advanced_read import (
        fetch_access_package_assignment_pages,
    )

    try:
        rows, pages_complete = fetch_access_package_assignment_pages(
            client,
            path,
            params,
        )
    except GraphNotConnectedError:
        return (), False, PACKAGE_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_error(PACKAGE_DISCOVERY_PERMISSION, error.details.request_id)
    except GraphNetworkError:
        return (), False, PACKAGE_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_error(error.details.message, error.details.request_id)
    except Exception:
        logger.exception("Unexpected Access Package assignment discovery failure")
        return (), False, PACKAGE_DISCOVERY_UNEXPECTED

    items: list[AccessPackageAssignmentInfo] = []
    row_complete = True
    for row in rows:
        assignment_id = row.get("id")
        if not isinstance(assignment_id, str) or not assignment_id:
            row_complete = False
            continue
        package = row.get("accessPackage")
        if not isinstance(package, dict):
            row_complete = False
            continue
        package_id = _text(package.get("id"))
        if not package_id:
            row_complete = False
            continue
        package_name = _text(package.get("displayName")) or package_id
        policy = row.get("assignmentPolicy")
        policy_id: str | None = None
        policy_name: str | None = None
        if isinstance(policy, dict):
            policy_id = _text(policy.get("id")) or None
            policy_name = _text(policy.get("displayName")) or policy_id
        state_raw = _text(row.get("state"))
        state = (
            DELIVERED_CANONICAL
            if state_raw.casefold() == DELIVERED_CANONICAL
            else state_raw.casefold() or DELIVERED_CANONICAL
        )
        items.append(
            AccessPackageAssignmentInfo(
                assignment_id=assignment_id,
                access_package_id=package_id,
                package_display_name=package_name,
                policy_id=policy_id,
                policy_display_name=policy_name,
                state=state,
            )
        )
    return tuple(items), pages_complete and row_complete, None


def discover_assignment_requests_for_package(
    client: GraphClient,
    access_package_id: str,
) -> tuple[tuple[AccessPackageRequestInfo, ...], bool, str | None]:
    escaped = _escape_odata_string(access_package_id)
    params = {
        "$filter": f"accessPackage/id eq '{escaped}'",
        "$expand": _ASSIGNMENT_REQUEST_EXPAND,
        "$top": "100",
    }
    try:
        rows, complete = fetch_entitlement_collection(
            client,
            _ASSIGNMENT_REQUESTS_PATH,
            params=params,
        )
    except GraphNotConnectedError:
        return (), False, PACKAGE_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_error(PACKAGE_DISCOVERY_PERMISSION, error.details.request_id)
    except GraphNetworkError:
        return (), False, PACKAGE_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_error(error.details.message, error.details.request_id)
    except Exception:
        logger.exception("Unexpected assignment request discovery failure")
        return (), False, PACKAGE_DISCOVERY_UNEXPECTED

    requests: list[AccessPackageRequestInfo] = []
    for row in rows:
        parsed = _parse_request_row(row, default_package_id=access_package_id)
        if parsed is not None:
            requests.append(parsed)
    return tuple(requests), complete, None


def get_access_package_assignment_request(
    client: GraphClient,
    request_id: str,
    *,
    default_package_id: str = "",
) -> tuple[AccessPackageRequestInfo | None, bool, str | None]:
    rid = request_id.strip()
    if not rid:
        raise ValueError("Assignment request ID is required.")
    path = f"{_ASSIGNMENT_REQUESTS_PATH}/{quote(rid, safe='')}"
    params = {"$expand": _ASSIGNMENT_REQUEST_EXPAND}
    try:
        payload = _entitlement_get(client, path, params=params)
    except GraphNotFoundError:
        return None, True, None
    except GraphNotConnectedError:
        return None, False, PACKAGE_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return None, False, _format_error(
            PACKAGE_DISCOVERY_PERMISSION,
            error.details.request_id,
        )
    except GraphNetworkError:
        return None, False, PACKAGE_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return None, False, _format_error(error.details.message, error.details.request_id)
    except Exception:
        logger.exception("Unexpected assignment request GET failure")
        return None, False, PACKAGE_DISCOVERY_UNEXPECTED
    if not isinstance(payload, dict):
        return None, False, PACKAGE_DISCOVERY_UNEXPECTED
    parsed = _parse_request_row(payload, default_package_id=default_package_id)
    if parsed is None:
        return None, False, None
    return parsed, True, None


def discover_matching_assignment_requests(
    client: GraphClient,
    *,
    target_id: str,
    access_package_id: str,
    assignment_policy_id: str,
) -> tuple[tuple[AccessPackageRequestInfo, ...], bool, str | None]:
    rows, complete, error = discover_assignment_requests_for_package(
        client,
        access_package_id,
    )
    if error is not None:
        return (), complete, error
    matched = tuple(
        row
        for row in rows
        if row.target_id.casefold() == target_id.casefold()
        and row.access_package_id.casefold() == access_package_id.casefold()
        and row.assignment_policy_id.casefold() == assignment_policy_id.casefold()
    )
    return matched, complete, None


def active_assignment_request_exists(
    client: GraphClient,
    *,
    target_id: str,
    access_package_id: str,
    assignment_policy_id: str,
) -> tuple[bool | None, bool]:
    """Return (active exists, complete). None means unreadable."""
    rows, complete, error = discover_matching_assignment_requests(
        client,
        target_id=target_id,
        access_package_id=access_package_id,
        assignment_policy_id=assignment_policy_id,
    )
    if error is not None:
        return None, False
    for row in rows:
        if request_is_in_progress(row.state):
            return True, complete
        if request_state_is_unknown(row.state):
            return None, complete
    return False, complete


def _nested_id(value: object, *keys: str) -> str:
    if not isinstance(value, dict):
        return ""
    for key in keys:
        found = _text(value.get(key))
        if found:
            return found
    return ""


def _parse_request_row(
    row: dict[str, object],
    *,
    default_package_id: str = "",
) -> AccessPackageRequestInfo | None:
    request_id = _text(row.get("id"))
    if not request_id:
        return None
    state = _text(row.get("state")) or "unknown"
    request_type = _text(row.get("requestType")) or ""
    assignment = row.get("assignment")
    if not isinstance(assignment, dict):
        return None
    target_id = _text(assignment.get("targetId")) or _nested_id(
        assignment.get("target"),
        "objectId",
        "id",
    )
    policy_id = _text(assignment.get("assignmentPolicyId")) or _nested_id(
        assignment.get("assignmentPolicy"),
        "id",
    )
    package_id = (
        _text(assignment.get("accessPackageId"))
        or _nested_id(assignment.get("accessPackage"), "id")
        or _nested_id(row.get("accessPackage"), "id")
        or default_package_id
    )
    if not target_id or not policy_id or not package_id:
        return None
    return AccessPackageRequestInfo(
        request_id=request_id,
        state=state,
        request_type=request_type,
        target_id=target_id,
        access_package_id=package_id,
        assignment_policy_id=policy_id,
    )


def _entitlement_get(
    client: GraphClient,
    path: str,
    *,
    params: dict[str, str] | None = None,
) -> object:
    try:
        return client.get(
            path,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
            params=params,
        )
    except GraphNotConnectedError:
        return client.get(
            path,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            params=params,
        )


def _format_error(message: str, request_id: str | None) -> str:
    if request_id:
        return f"{message} (Request ID: {request_id})"
    return message
