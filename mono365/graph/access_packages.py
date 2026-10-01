"""Entitlement Management access package read helpers."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.offboarding_advanced_read import (
    _DELIVERED_CANONICAL,
    _DELIVERED_FILTER_VALUE,
    _PACKAGE_DISCOVERY_NETWORK,
    _PACKAGE_DISCOVERY_NO_TOKEN,
    _PACKAGE_DISCOVERY_PERMISSION,
    _PACKAGE_DISCOVERY_UNEXPECTED,
)

logger = logging.getLogger(__name__)

_ACCESS_PACKAGES_PATH = "/identityGovernance/entitlementManagement/accessPackages"
_ASSIGNMENT_REQUESTS_PATH = (
    "/identityGovernance/entitlementManagement/assignmentRequests"
)


@dataclass(frozen=True, slots=True)
class AccessPackageInfo:
    access_package_id: str
    display_name: str
    is_hidden: bool


@dataclass(frozen=True, slots=True)
class AccessPackagePolicyInfo:
    policy_id: str
    display_name: str
    access_package_id: str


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
    target_id: str
    access_package_id: str
    assignment_policy_id: str


def _escape_odata_string(value: str) -> str:
    return value.replace("'", "''")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def search_access_packages_by_display_name(
    client: GraphClient,
    query: str,
) -> tuple[tuple[AccessPackageInfo, ...], bool]:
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
    return _packages_from_rows(rows), complete


def list_all_access_packages(
    client: GraphClient,
) -> tuple[tuple[AccessPackageInfo, ...], bool]:
    rows, complete = fetch_all_access_package_catalog_rows(client)
    return _packages_from_rows(rows), complete


def fetch_all_access_package_catalog_rows(
    client: GraphClient,
) -> tuple[tuple[dict[str, object], ...], bool]:
    params = {"$expand": "assignmentPolicies", "$top": "100"}
    return _fetch_access_packages(client, params)


def policies_for_package_row(row: dict[str, object]) -> tuple[AccessPackagePolicyInfo, ...]:
    package_id = _text(row.get("id"))
    if not package_id:
        return ()
    policies = row.get("assignmentPolicies")
    if not isinstance(policies, list):
        return ()
    items: list[AccessPackagePolicyInfo] = []
    for policy in policies:
        if not isinstance(policy, dict):
            continue
        policy_id = _text(policy.get("id"))
        if not policy_id:
            continue
        items.append(
            AccessPackagePolicyInfo(
                policy_id=policy_id,
                display_name=_text(policy.get("displayName")) or policy_id,
                access_package_id=package_id,
            )
        )
    return tuple(items)


def _packages_from_rows(
    rows: tuple[dict[str, object], ...],
) -> tuple[AccessPackageInfo, ...]:
    packages: list[AccessPackageInfo] = []
    for row in rows:
        package_id = _text(row.get("id"))
        if not package_id:
            continue
        packages.append(
            AccessPackageInfo(
                access_package_id=package_id,
                display_name=_text(row.get("displayName")) or package_id,
                is_hidden=bool(row.get("isHidden")),
            )
        )
    return tuple(packages)


def _fetch_access_packages(
    client: GraphClient,
    params: dict[str, str],
) -> tuple[tuple[dict[str, object], ...], bool]:
    from mono365.graph.offboarding_advanced_read import _fetch_collection_pages_with_params

    try:
        return _fetch_collection_pages_with_params(
            client,
            _ACCESS_PACKAGES_PATH,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        )
    except GraphNotConnectedError:
        return _fetch_collection_pages_with_params(
            client,
            _ACCESS_PACKAGES_PATH,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
        )


def discover_delivered_assignments_for_user(
    client: GraphClient,
    object_id: str,
    *,
    include_assignment_policy: bool = True,
) -> tuple[tuple[AccessPackageAssignmentInfo, ...], bool, str | None]:
    from mono365.graph.offboarding_advanced_read import fetch_access_package_assignment_pages

    path = "/identityGovernance/entitlementManagement/assignments"
    expand = "target,accessPackage"
    if include_assignment_policy:
        expand = f"{expand},assignmentPolicy"
    params = {
        "$filter": (
            f"target/objectId eq '{object_id}' and state eq '{_DELIVERED_FILTER_VALUE}'"
        ),
        "$expand": expand,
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
        return (), False, _format_error(_PACKAGE_DISCOVERY_PERMISSION, error.details.request_id)
    except GraphNetworkError:
        return (), False, _PACKAGE_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_error(error.details.message, error.details.request_id)
    except Exception:
        logger.exception("Unexpected Access Package assignment discovery failure")
        return (), False, _PACKAGE_DISCOVERY_UNEXPECTED

    items: list[AccessPackageAssignmentInfo] = []
    row_complete = True
    for row in rows:
        assignment_id = row.get("id")
        if not isinstance(assignment_id, str) or not assignment_id:
            row_complete = False
            continue
        package = row.get("accessPackage")
        package_id = ""
        package_name = assignment_id
        if isinstance(package, dict):
            package_id = _text(package.get("id")) or ""
            package_name = _text(package.get("displayName")) or package_id or assignment_id
        policy = row.get("assignmentPolicy")
        policy_id: str | None = None
        policy_name: str | None = None
        if isinstance(policy, dict):
            policy_id = _text(policy.get("id")) or None
            policy_name = _text(policy.get("displayName")) or policy_id
        state_raw = _text(row.get("state"))
        state = (
            _DELIVERED_CANONICAL
            if state_raw.casefold() == _DELIVERED_CANONICAL
            else state_raw.casefold() or _DELIVERED_CANONICAL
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


def _format_error(message: str, request_id: str | None) -> str:
    if request_id:
        return f"{message} (Request ID: {request_id})"
    return message


def active_assignment_request_exists(
    client: GraphClient,
    *,
    target_id: str,
    access_package_id: str,
    assignment_policy_id: str,
) -> tuple[bool | None, bool]:
    """Return (exists, complete). None means unreadable."""
    escaped_pkg = _escape_odata_string(access_package_id)
    escaped_policy = _escape_odata_string(assignment_policy_id)
    escaped_target = _escape_odata_string(target_id)
    params = {
        "$filter": (
            f"assignment/accessPackage/id eq '{escaped_pkg}' and "
            f"assignment/assignmentPolicyId eq '{escaped_policy}' and "
            f"assignment/targetId eq '{escaped_target}'"
        ),
        "$top": "25",
    }
    from mono365.graph.offboarding_advanced_read import _fetch_collection_pages_with_params

    try:
        try:
            rows, complete = _fetch_collection_pages_with_params(
                client,
                _ASSIGNMENT_REQUESTS_PATH,
                params=params,
                capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
            )
        except GraphNotConnectedError:
            rows, complete = _fetch_collection_pages_with_params(
                client,
                _ASSIGNMENT_REQUESTS_PATH,
                params=params,
                capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            )
    except (GraphPermissionError, GraphNotConnectedError, GraphNetworkError, GraphRequestError):
        return None, False
    active_states = {
        "submitted",
        "pendingapproval",
        "delivering",
        "scheduled",
    }
    for row in rows:
        state = _text(row.get("state")).casefold()
        if state in active_states:
            return True, complete
    return False, complete
