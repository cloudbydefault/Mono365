"""Shared Entitlement Management Graph collection reads."""

from __future__ import annotations

from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import GraphNotConnectedError

DELIVERED_FILTER_VALUE = "Delivered"
DELIVERED_CANONICAL = "delivered"

PACKAGE_DISCOVERY_PERMISSION = (
    "Microsoft Graph denied Access Package discovery. The delegated permission "
    "or signed-in administrator role may not permit Entitlement Management "
    "assignment access."
)
PACKAGE_DISCOVERY_NETWORK = (
    "Microsoft Graph could not be reached while discovering Access Package "
    "assignments."
)
PACKAGE_DISCOVERY_UNEXPECTED = (
    "Access Package discovery failed due to an unexpected error."
)
PACKAGE_DISCOVERY_NO_TOKEN = (
    "Access Package discovery permission is not available in the current Mono365 "
    "session. Sign out and reconnect after granting Entitlement Management "
    "permissions."
)


def fetch_collection_pages_with_params(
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


def fetch_access_package_assignment_pages(
    client: GraphClient,
    path: str,
    params: dict[str, str],
) -> tuple[tuple[dict[str, object], ...], bool]:
    """List assignments; fall back READ→READWRITE only on token failure."""
    try:
        return fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        )
    except GraphNotConnectedError:
        return fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
        )


def fetch_entitlement_collection(
    client: GraphClient,
    path: str,
    *,
    params: dict[str, str],
) -> tuple[tuple[dict[str, object], ...], bool]:
    try:
        return fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        )
    except GraphNotConnectedError:
        return fetch_collection_pages_with_params(
            client,
            path,
            params=params,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
        )
