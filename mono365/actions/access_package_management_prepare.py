"""Build frozen manage access packages scope."""

from __future__ import annotations

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
    AccessPackageRemoveAssignment,
    AccessPackageRemoveItem,
    AccessPackageTargetPreview,
    validate_mutual_exclusion,
)
from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
    policy_status_label,
)
from mono365.graph.access_packages import (
    discover_delivered_assignments_for_user,
    fetch_all_access_package_catalog_rows,
    policies_for_package_row,
)
from mono365.graph.client import GraphClient
from mono365.graph.users import GraphUsers


def build_access_package_management_scope(
    *,
    tenant_id: str,
    users: GraphUsers,
    client: GraphClient,
    targets: tuple[AccessPackageManagementTarget, ...],
    assign_keys: tuple[tuple[str, str], ...],
    remove_package_ids: tuple[str, ...],
    remove_assignment_ids: dict[tuple[str, str], str],
) -> AccessPackageManagementScope:
    assign_package_ids = frozenset(key[0] for key in assign_keys)
    validate_mutual_exclusion(assign_package_ids, frozenset(remove_package_ids))
    if not assign_keys and not remove_package_ids:
        raise ValueError("Select at least one access package to assign or remove.")
    if not targets:
        raise ValueError("Select at least one user target.")

    refreshed = _refresh_targets(users, targets)
    assign_items = _resolve_assign_items(client, assign_keys)
    remove_items = _resolve_remove_items(client, remove_package_ids)
    per_user_assignments: list[tuple[AccessPackageRemoveAssignment, ...]] = []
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
        delivered_packages = {
            item.access_package_id.casefold(): item for item in delivered
        }
        user_remove_rows: list[AccessPackageRemoveAssignment] = []
        assign_missing = assign_already = remove_assigned = remove_absent = 0
        for item in assign_items:
            if item.access_package_id.casefold() in delivered_packages:
                assign_already += 1
            else:
                assign_missing += 1
        for item in remove_items:
            key = (target.object_id.casefold(), item.access_package_id.casefold())
            assignment_id = remove_assignment_ids.get(key)
            if assignment_id is None:
                remove_absent += 1
                continue
            if item.access_package_id.casefold() not in delivered_packages:
                remove_absent += 1
                continue
            remove_assigned += 1
            delivered_row = delivered_packages[item.access_package_id.casefold()]
            user_remove_rows.append(
                AccessPackageRemoveAssignment(
                    object_id=target.object_id,
                    assignment_id=assignment_id,
                    policy_id=delivered_row.policy_id,
                    policy_display_name=delivered_row.policy_display_name,
                )
            )
        per_user_assignments.append(tuple(user_remove_rows))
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
        remove_assignments_by_user=tuple(per_user_assignments),
        target_previews=tuple(previews),
    )


def _refresh_targets(
    users: GraphUsers,
    targets: tuple[AccessPackageManagementTarget, ...],
) -> tuple[AccessPackageManagementTarget, ...]:
    seen: set[str] = set()
    refreshed: list[AccessPackageManagementTarget] = []
    for target in targets:
        key = target.object_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        live = users.get(target.object_id)
        refreshed.append(
            AccessPackageManagementTarget(
                object_id=live.id,
                display_name=live.display_name or target.display_name,
                user_principal_name=live.user_principal_name or target.user_principal_name,
            )
        )
    return tuple(refreshed)


def _resolve_assign_items(
    client: GraphClient,
    assign_keys: tuple[tuple[str, str], ...],
) -> tuple[AccessPackageAssignItem, ...]:
    if not assign_keys:
        return ()
    rows, complete = fetch_all_access_package_catalog_rows(client)
    if not complete:
        raise ValueError("Access Package catalog read was incomplete.")
    by_id = {
        _text(row.get("id")): row for row in rows if _text(row.get("id"))
    }
    items: list[AccessPackageAssignItem] = []
    for package_id, policy_id in assign_keys:
        row = by_id.get(package_id)
        if row is None:
            raise ValueError(f"Access Package {package_id} is no longer available.")
        policy_row = _policy_dict(row, policy_id)
        if policy_row is None:
            raise ValueError(
                f"Assignment policy {policy_id} is no longer available for this package."
            )
        kind = classify_assignment_policy(policy_row)
        if kind is not AccessPackagePolicyKind.DIRECT_ASSIGNMENT:
            raise ValueError(
                f"Policy “{policy_status_label(kind)}” cannot be used for administrator assign."
            )
        policy_info = next(
            (p for p in policies_for_package_row(row) if p.policy_id == policy_id),
            None,
        )
        items.append(
            AccessPackageAssignItem(
                access_package_id=package_id,
                display_name=_text(row.get("displayName")) or package_id,
                assignment_policy_id=policy_id,
                policy_display_name=policy_info.display_name if policy_info else policy_id,
                policy_kind=kind,
            )
        )
    return tuple(items)


def _resolve_remove_items(
    client: GraphClient,
    remove_package_ids: tuple[str, ...],
) -> tuple[AccessPackageRemoveItem, ...]:
    if not remove_package_ids:
        return ()
    rows, complete = fetch_all_access_package_catalog_rows(client)
    if not complete:
        raise ValueError("Access Package catalog read was incomplete.")
    by_id = {_text(row.get("id")): row for row in rows if _text(row.get("id"))}
    items: list[AccessPackageRemoveItem] = []
    for package_id in remove_package_ids:
        row = by_id.get(package_id)
        if row is None:
            raise ValueError(f"Access Package {package_id} is no longer available.")
        items.append(
            AccessPackageRemoveItem(
                access_package_id=package_id,
                display_name=_text(row.get("displayName")) or package_id,
            )
        )
    return tuple(items)


def _policy_dict(row: dict[str, object], policy_id: str) -> dict[str, object] | None:
    policies = row.get("assignmentPolicies")
    if not isinstance(policies, list):
        return None
    for policy in policies:
        if isinstance(policy, dict) and _text(policy.get("id")) == policy_id:
            return policy
    return None


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""
