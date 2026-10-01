"""Live Microsoft Graph group search for Access workflows."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_groups import classify_group, group_metadata_select
from mono365.actions.offboarding_inventory import GroupMembershipInventory
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages


def _escape_odata_literal(value: str) -> str:
    return value.replace("'", "''")


def search_groups_by_display_name_prefix(
    client: GraphClient,
    query: str,
) -> tuple[tuple[GroupMembershipInventory, ...], bool]:
    """Narrow startsWith displayName search; returns classified groups and pagination complete."""
    needle = query.strip()
    if not needle:
        return (), True
    escaped = _escape_odata_literal(needle)
    filter_expr = f"startsWith(displayName,'{escaped}')"
    return _fetch_classified_groups(client, filter_expr)


def search_groups_by_mail(
    client: GraphClient,
    mail: str,
) -> tuple[tuple[GroupMembershipInventory, ...], bool]:
    needle = mail.strip()
    if not needle or "@" not in needle:
        return (), True
    escaped = _escape_odata_literal(needle)
    filter_expr = f"mail eq '{escaped}'"
    return _fetch_classified_groups(client, filter_expr)


def list_all_groups(
    client: GraphClient,
) -> tuple[tuple[GroupMembershipInventory, ...], bool]:
    return _fetch_classified_groups(client, None)


def _fetch_classified_groups(
    client: GraphClient,
    filter_expr: str | None,
) -> tuple[tuple[GroupMembershipInventory, ...], bool]:
    select = group_metadata_select()
    if filter_expr:
        path = (
            f"/groups?$filter={quote(filter_expr, safe='')}"
            f"&$select={quote(select, safe=',')}"
        )
    else:
        path = f"/groups?$select={quote(select, safe=',')}"
    rows, complete = fetch_collection_pages(
        client,
        path,
        capability=GraphCapability.GROUPS_READ,
    )
    classified = tuple(classify_group(row) for row in rows if row.get("id"))
    return classified, complete
