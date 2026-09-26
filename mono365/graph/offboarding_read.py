"""Live Graph reads for offboarding discovery."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_groups import classify_group, group_membership_select
from mono365.actions.offboarding_inventory import (
    GroupMembershipInventory,
    LicenseAssignmentInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_policy import is_external_user
from mono365.actions.targets import ActionTarget
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.models import LiveUser
from mono365.graph.users import GraphUsers


def discover_offboarding_inventory(
    targets: tuple[ActionTarget, ...],
    users: GraphUsers,
    client: GraphClient,
) -> OffboardingInventory:
    entries: list[OffboardingUserInventory] = []
    for target in targets:
        if target.object_id is None:
            continue
        live = target.live_user
        if live is None:
            try:
                live = users.get(target.object_id)
            except Exception:
                live = None
        entries.append(_discover_user(target.object_id, live, client))
    return OffboardingInventory(tuple(entries))


def _discover_user(
    object_id: str,
    live: LiveUser | None,
    client: GraphClient,
) -> OffboardingUserInventory:
    if live is None:
        live = LiveUser(
            id=object_id,
            display_name=None,
            user_principal_name=None,
            mail=None,
            account_enabled=None,
            user_type=None,
            external_user_state=None,
            on_premises_sync_enabled=None,
        )
    groups, groups_complete = _discover_groups(client, object_id)
    licenses, licenses_complete = _discover_licenses(client, object_id)
    return OffboardingUserInventory(
        object_id=object_id,
        display_name=live.display_name or "—",
        user_principal_name=live.user_principal_name or "—",
        account_enabled=live.account_enabled,
        user_type=live.user_type,
        is_external=is_external_user(live),
        groups=groups,
        licenses=licenses,
        groups_discovery_complete=groups_complete,
        licenses_discovery_complete=licenses_complete,
    )


def _discover_groups(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[GroupMembershipInventory, ...], bool]:
    path = (
        f"/users/{quote(object_id, safe='')}/memberOf/microsoft.graph.group"
        f"?$select={group_membership_select()}"
    )
    try:
        rows, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.GROUP_MEMBERS_READ,
        )
    except Exception:
        return (), False
    classified = tuple(classify_group(row) for row in rows)
    return classified, complete


def _discover_licenses(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple[LicenseAssignmentInventory, ...], bool]:
    path = f"/users/{quote(object_id, safe='')}/licenseAssignmentStates"
    try:
        states, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.USERS_READ,
        )
    except Exception:
        return (), False
    sku_names = _license_display_names(client, object_id)
    direct: dict[str, LicenseAssignmentInventory] = {}
    inherited: dict[str, LicenseAssignmentInventory] = {}
    for row in states:
        sku_id = row.get("skuId")
        if not isinstance(sku_id, str) or not sku_id:
            continue
        assigned_by_group = row.get("assignedByGroup")
        display = sku_names.get(sku_id, sku_id)
        if assigned_by_group is None:
            direct[sku_id] = LicenseAssignmentInventory(
                sku_id=sku_id,
                display_name=display,
                assignment="Direct",
                action="Remove if selected",
            )
        else:
            group_label = (
                assigned_by_group
                if isinstance(assigned_by_group, str)
                else "group"
            )
            inherited[sku_id] = LicenseAssignmentInventory(
                sku_id=sku_id,
                display_name=display,
                assignment="Group inherited",
                action="Preserve",
                assigned_by_group=group_label,
            )
    combined = tuple(direct.values()) + tuple(inherited.values())
    return combined, complete


def _license_display_names(
    client: GraphClient,
    object_id: str,
) -> dict[str, str]:
    path = f"/users/{quote(object_id, safe='')}/licenseDetails"
    try:
        rows, _complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.USERS_READ,
        )
    except Exception:
        return {}
    names: dict[str, str] = {}
    for row in rows:
        sku_id = row.get("skuId")
        sku_part = row.get("skuPartNumber")
        if isinstance(sku_id, str) and sku_id:
            names[sku_id] = (
                sku_part if isinstance(sku_part, str) and sku_part else sku_id
            )
    return names
