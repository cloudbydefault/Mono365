"""Live Graph reads for offboarding discovery."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_groups import (
    classify_group,
    group_membership_id_select,
    group_metadata_select,
)
from mono365.actions.offboarding_inventory import (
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
from mono365.graph.offboarding_advanced_read import (
    discover_access_packages,
    discover_direct_directory_roles,
    discover_eligible_directory_roles,
    discover_enterprise_apps,
    discover_manager,
)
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
        live_ok = live is not None
        if live is None:
            try:
                live = users.get(target.object_id)
                live_ok = True
            except Exception:
                live_ok = False
                live = None
        if live is None:
            entries.append(
                OffboardingUserInventory(
                    object_id=target.object_id,
                    display_name=target.display_name or "—",
                    user_principal_name=target.user_principal_name or "—",
                    account_enabled=None,
                    user_type=None,
                    is_external=False,
                    groups=(),
                    licenses=(),
                    groups_membership_complete=False,
                    groups_metadata_complete=False,
                    licenses_discovery_complete=False,
                    live_refresh_complete=False,
                    manager_discovery_complete=False,
                    enterprise_apps_discovery_complete=False,
                    access_packages_discovery_complete=False,
                    direct_roles_discovery_complete=False,
                    eligible_roles_discovery_complete=False,
                )
            )
            continue
        entries.append(_discover_user(target.object_id, live, client, live_ok))
    return OffboardingInventory(tuple(entries))


def _discover_user(
    object_id: str,
    live: LiveUser,
    client: GraphClient,
    live_refresh_complete: bool,
) -> OffboardingUserInventory:
    groups, membership_complete, metadata_complete = _discover_groups(client, object_id)
    licenses, licenses_complete = _discover_licenses(client, object_id)
    manager, manager_complete = discover_manager(client, object_id)
    enterprise_apps, apps_complete = discover_enterprise_apps(client, object_id)
    access_packages, packages_complete, packages_error = discover_access_packages(
        client, object_id
    )
    direct_roles, direct_roles_complete, direct_roles_error = (
        discover_direct_directory_roles(client, object_id)
    )
    eligible_roles, eligible_complete, eligible_error = discover_eligible_directory_roles(
        client, object_id
    )
    return OffboardingUserInventory(
        object_id=object_id,
        display_name=live.display_name or "—",
        user_principal_name=live.user_principal_name or "—",
        account_enabled=live.account_enabled,
        user_type=live.user_type,
        is_external=is_external_user(live),
        groups=groups,
        licenses=licenses,
        groups_membership_complete=membership_complete,
        groups_metadata_complete=metadata_complete,
        licenses_discovery_complete=licenses_complete,
        live_refresh_complete=live_refresh_complete,
        manager=manager,
        manager_discovery_complete=manager_complete,
        enterprise_apps=enterprise_apps,
        enterprise_apps_discovery_complete=apps_complete,
        access_packages=access_packages,
        access_packages_discovery_complete=packages_complete,
        access_packages_discovery_error=packages_error,
        direct_directory_roles=direct_roles,
        direct_roles_discovery_complete=direct_roles_complete,
        direct_roles_discovery_error=direct_roles_error,
        eligible_directory_roles=eligible_roles,
        eligible_roles_discovery_complete=eligible_complete,
        eligible_roles_discovery_error=eligible_error,
    )


def _discover_groups(
    client: GraphClient,
    object_id: str,
) -> tuple[tuple, bool, bool]:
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
        return (), False, False
    classified: list = []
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
    return tuple(classified), membership_complete, metadata_complete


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
                assigned_by_group if isinstance(assigned_by_group, str) else "group"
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
