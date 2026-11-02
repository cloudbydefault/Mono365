"""Live Graph reads for direct group memberships (shared with tools and offboarding)."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from mono365.actions.offboarding_groups import (
    classify_group,
    group_membership_id_select,
    group_metadata_select,
)
from mono365.actions.offboarding_inventory import GroupMembershipInventory
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages


@dataclass(frozen=True, slots=True)
class DirectGroupMembershipReadResult:
    groups: tuple[GroupMembershipInventory, ...]
    membership_complete: bool
    metadata_complete: bool


@dataclass(frozen=True, slots=True)
class DirectGroupMembershipIdsResult:
    group_ids: frozenset[str]
    complete: bool


def read_direct_group_membership_ids(
    client: GraphClient,
    object_id: str,
) -> DirectGroupMembershipIdsResult:
    """Enumerate direct group membership object IDs only (no metadata fetches)."""
    path = (
        f"/users/{quote(object_id, safe='')}/memberOf/microsoft.graph.group"
        f"?$select={group_membership_id_select()}"
    )
    try:
        rows, membership_complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.GROUP_MEMBERS_READ,
        )
    except Exception:
        return DirectGroupMembershipIdsResult(frozenset(), False)
    ids: set[str] = set()
    for row in rows:
        group_id = row.get("id")
        if isinstance(group_id, str) and group_id:
            ids.add(group_id)
    return DirectGroupMembershipIdsResult(frozenset(ids), membership_complete)


def read_direct_group_memberships(
    client: GraphClient,
    object_id: str,
    *,
    strict_collection: bool = False,
) -> DirectGroupMembershipReadResult:
    """Enumerate direct group memberships via memberOf (not transitive)."""
    path = (
        f"/users/{quote(object_id, safe='')}/memberOf/microsoft.graph.group"
        f"?$select={group_membership_id_select()}"
    )
    try:
        rows, membership_complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.GROUP_MEMBERS_READ,
            strict_collection=strict_collection,
        )
    except Exception:
        return DirectGroupMembershipReadResult((), False, False)
    classified: list[GroupMembershipInventory] = []
    metadata_complete = True
    for row in rows:
        group_id = row.get("id")
        if not isinstance(group_id, str) or not group_id:
            metadata_complete = False
            classified.append(
                classify_group({"_metadata_verified": False, "displayName": "—"})
            )
            continue
        metadata = _fetch_group_metadata(client, group_id)
        if metadata is None:
            metadata_complete = False
            classified.append(
                classify_group(
                    {
                        "id": group_id,
                        "displayName": group_id,
                        "_metadata_verified": False,
                    }
                )
            )
            continue
        classified.append(classify_group(metadata))
    return DirectGroupMembershipReadResult(
        tuple(classified),
        membership_complete,
        metadata_complete,
    )


def read_classified_group_metadata(
    client: GraphClient,
    group_id: str,
) -> GroupMembershipInventory | None:
    metadata = _fetch_group_metadata(client, group_id)
    if metadata is None:
        return None
    return classify_group(metadata)


def _fetch_group_metadata(
    client: GraphClient,
    group_id: str,
) -> dict[str, object] | None:
    path = f"/groups/{quote(group_id, safe='')}?$select={group_metadata_select()}"
    try:
        payload = client.get(path, capability=GraphCapability.GROUPS_READ)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    return payload
