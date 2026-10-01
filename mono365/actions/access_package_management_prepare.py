"""Build frozen manage access packages scope."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
    AccessPackageRemoveAssignment,
    AccessPackageRemoveItem,
    AccessPackageTargetAssignments,
    AccessPackageTargetPreview,
    validate_mutual_exclusion,
)
from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
    policy_expiration_summary,
    policy_status_label,
)
from mono365.graph.access_packages import (
    AccessPackageCatalogRow,
    discover_delivered_assignments_for_user,
    fetch_all_access_package_catalog_rows,
)
from mono365.graph.client import GraphClient
from mono365.graph.users import GraphUsers


@dataclass(frozen=True, slots=True)
class _CatalogSnapshot:
    rows: tuple[AccessPackageCatalogRow, ...]


def build_access_package_management_scope(
    *,
    tenant_id: str,
    users: GraphUsers,
    client: GraphClient,
    targets: tuple[AccessPackageManagementTarget, ...],
    assign_keys: tuple[tuple[str, str], ...],
    remove_package_ids: tuple[str, ...],
) -> AccessPackageManagementScope:
    if not targets:
        raise ValueError("Select at least one user target.")
    _reject_duplicate_targets(targets)
    assign_package_ids = frozenset(key[0] for key in assign_keys)
    validate_mutual_exclusion(assign_package_ids, frozenset(remove_package_ids))
    if not assign_keys and not remove_package_ids:
        raise ValueError("Select at least one access package to assign or remove.")
    refreshed = _refresh_targets(users, targets)
    catalog = _load_catalog_snapshot(client)
    assign_items = _resolve_assign_items(catalog, assign_keys)
    remove_items = _resolve_remove_items(catalog, remove_package_ids)

    remove_by_target: list[AccessPackageTargetAssignments] = []
    previews: list[AccessPackageTargetPreview] = []

    for target in refreshed:
        delivered, complete, error = discover_delivered_assignments_for_user(
            client,
            target.object_id,
        )
        if not complete or error is not None:
            raise ValueError(
                f"Could not read current Access Package assignments for "
                f"{target.display_name}."
            )
        by_package: dict[str, list] = defaultdict(list)
        for item in delivered:
            by_package[item.access_package_id.casefold()].append(item)

        user_remove_rows: list[AccessPackageRemoveAssignment] = []
        assign_missing = assign_already = remove_assigned = remove_absent = 0
        for item in assign_items:
            if item.access_package_id.casefold() in by_package:
                assign_already += 1
            else:
                assign_missing += 1
        for item in remove_items:
            matches = by_package.get(item.access_package_id.casefold(), [])
            if not matches:
                remove_absent += 1
                continue
            if len(matches) > 1:
                raise ValueError(
                    "Multiple delivered Access Package assignments were found for "
                    f"{target.display_name} / {item.display_name}. "
                    "Mono365 will not guess which assignment to remove."
                )
            row = matches[0]
            remove_assigned += 1
            user_remove_rows.append(
                AccessPackageRemoveAssignment(
                    object_id=target.object_id,
                    access_package_id=item.access_package_id,
                    package_display_name=item.display_name,
                    assignment_id=row.assignment_id,
                    policy_id=row.policy_id,
                    policy_display_name=row.policy_display_name,
                    assignment_state=row.state,
                )
            )
        remove_by_target.append(
            AccessPackageTargetAssignments(
                object_id=target.object_id,
                assignments=tuple(user_remove_rows),
            )
        )
        previews.append(
            AccessPackageTargetPreview(
                object_id=target.object_id,
                display_name=target.display_name,
                assign_missing=assign_missing,
                assign_already_assigned=assign_already,
                remove_assigned=remove_assigned,
                remove_already_absent=remove_absent,
            )
        )

    return AccessPackageManagementScope(
        tenant_id=tenant_id,
        targets=refreshed,
        assign_items=assign_items,
        remove_items=remove_items,
        remove_assignments_by_target=tuple(remove_by_target),
        target_previews=tuple(previews),
    )


def _reject_duplicate_targets(
    targets: tuple[AccessPackageManagementTarget, ...],
) -> None:
    seen: set[str] = set()
    for target in targets:
        key = target.object_id.casefold()
        if key in seen:
            raise ValueError("Duplicate user target in Access Package scope.")
        seen.add(key)


def _load_catalog_snapshot(client: GraphClient) -> _CatalogSnapshot:
    rows, complete = fetch_all_access_package_catalog_rows(client)
    if not complete:
        raise ValueError("Access Package catalog read was incomplete.")
    return _CatalogSnapshot(rows)


def _refresh_targets(
    users: GraphUsers,
    targets: tuple[AccessPackageManagementTarget, ...],
) -> tuple[AccessPackageManagementTarget, ...]:
    refreshed: list[AccessPackageManagementTarget] = []
    for target in targets:
        live = users.get(target.object_id)
        refreshed.append(
            AccessPackageManagementTarget(
                object_id=live.id,
                display_name=live.display_name or target.display_name,
                user_principal_name=live.user_principal_name or target.user_principal_name,
            )
        )
    return tuple(refreshed)


def _catalog_by_package_id(
    snapshot: _CatalogSnapshot,
) -> dict[str, AccessPackageCatalogRow]:
    return {row.package.access_package_id: row for row in snapshot.rows}


def _resolve_assign_items(
    snapshot: _CatalogSnapshot,
    assign_keys: tuple[tuple[str, str], ...],
) -> tuple[AccessPackageAssignItem, ...]:
    if not assign_keys:
        return ()
    by_id = _catalog_by_package_id(snapshot)
    items: list[AccessPackageAssignItem] = []
    for package_id, policy_id in assign_keys:
        row = by_id.get(package_id)
        if row is None:
            raise ValueError(f"Access Package {package_id} is no longer available.")
        policy = next((p for p in row.policies if p.policy_id == policy_id), None)
        if policy is None:
            raise ValueError(
                f"Assignment policy {policy_id} is no longer available for this package."
            )
        kind = classify_assignment_policy(policy.policy_record)
        if kind is not AccessPackagePolicyKind.DIRECT_ASSIGNMENT:
            raise ValueError(
                f"Policy “{policy_status_label(kind)}” cannot be used for administrator assign."
            )
        items.append(
            AccessPackageAssignItem(
                access_package_id=package_id,
                display_name=row.package.display_name,
                assignment_policy_id=policy_id,
                policy_display_name=policy.display_name,
                policy_kind=kind,
                policy_expiration_summary=policy.expiration_summary,
            )
        )
    return tuple(items)


def _resolve_remove_items(
    snapshot: _CatalogSnapshot,
    remove_package_ids: tuple[str, ...],
) -> tuple[AccessPackageRemoveItem, ...]:
    if not remove_package_ids:
        return ()
    by_id = _catalog_by_package_id(snapshot)
    items: list[AccessPackageRemoveItem] = []
    for package_id in remove_package_ids:
        row = by_id.get(package_id)
        if row is None:
            raise ValueError(f"Access Package {package_id} is no longer available.")
        items.append(
            AccessPackageRemoveItem(
                access_package_id=package_id,
                display_name=row.package.display_name,
            )
        )
    return tuple(items)
