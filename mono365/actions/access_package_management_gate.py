"""Global execution gate for manage access packages."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.access_package_management import (
    AccessPackageManagementScope,
    remove_assignments_for_user,
)
from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.access_packages import (
    discover_delivered_assignments_for_user,
    fetch_all_access_package_catalog_rows,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.users import GraphUsers

_GRAPH_ERRORS = (
    GraphNotConnectedError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)

_TARGET_SET_MISMATCH = (
    "Action targets no longer match the frozen access package scope. "
    "No access package changes were made."
)


@dataclass(frozen=True, slots=True)
class AccessPackageGateResult:
    block_message: str | None
    ordered_targets: tuple[ActionTarget, ...]
    refreshed_users: tuple[tuple[str, str, str], ...] = ()

    def display_name_by_id(self) -> dict[str, str]:
        return {key: name for key, _upn, name in self.refreshed_users}


def validate_execution_target_set(
    scope: AccessPackageManagementScope,
    targets: tuple[ActionTarget, ...],
) -> str | None:
    frozen_ids = {value.object_id.casefold() for value in scope.targets}
    seen: set[str] = set()
    execution_ids: set[str] = set()
    for action_target in targets:
        object_id = action_target.object_id
        if object_id is None:
            return _TARGET_SET_MISMATCH
        key = object_id.casefold()
        if key in seen:
            return _TARGET_SET_MISMATCH
        seen.add(key)
        execution_ids.add(key)
    if execution_ids != frozen_ids:
        return _TARGET_SET_MISMATCH
    return None


def ordered_action_targets(
    scope: AccessPackageManagementScope,
    targets: tuple[ActionTarget, ...],
) -> tuple[ActionTarget, ...]:
    by_id = {
        target.object_id.casefold(): target
        for target in targets
        if target.object_id is not None
    }
    ordered: list[ActionTarget] = []
    for frozen in scope.targets:
        key = frozen.object_id.casefold()
        if key in by_id:
            ordered.append(by_id[key])
            continue
        ordered.append(
            ActionTarget(
                target_type="user",
                object_id=frozen.object_id,
                display_name=frozen.display_name,
                user_principal_name=frozen.user_principal_name,
                origin=ActionTargetOrigin.SNAPSHOT,
                live_user=None,
            )
        )
    return tuple(ordered)


def run_access_package_global_gate(
    scope: AccessPackageManagementScope,
    targets: tuple[ActionTarget, ...],
    users: GraphUsers,
    client: GraphClient,
    *,
    session_tenant_id: str,
    granted_capabilities: frozenset[GraphCapability],
) -> AccessPackageGateResult:
    ordered_for_results = ordered_action_targets(scope, targets)

    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return AccessPackageGateResult(
            "Authenticated tenant does not match the frozen access package scope.",
            ordered_for_results,
        )

    if GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE not in granted_capabilities:
        return AccessPackageGateResult(
            "Entitlement Management write permission is not available.",
            ordered_for_results,
        )

    set_error = validate_execution_target_set(scope, targets)
    if set_error is not None:
        return AccessPackageGateResult(set_error, ordered_for_results)

    target_by_id = {
        target.object_id.casefold(): target
        for target in targets
        if target.object_id is not None
    }
    ordered_targets = tuple(
        target_by_id[frozen.object_id.casefold()] for frozen in scope.targets
    )

    refreshed: list[tuple[str, str, str]] = []
    for frozen in scope.targets:
        action_target = target_by_id[frozen.object_id.casefold()]
        object_id = action_target.object_id
        assert object_id is not None
        try:
            live = users.get(object_id)
        except GraphNotFoundError:
            return AccessPackageGateResult(
                "A target user is no longer available in the connected tenant.",
                ordered_for_results,
            )
        except _GRAPH_ERRORS as error:
            if isinstance(error, GraphPermissionError):
                return AccessPackageGateResult(
                    error.details.message,
                    ordered_for_results,
                )
            if isinstance(error, GraphRequestError):
                return AccessPackageGateResult(
                    error.details.message,
                    ordered_for_results,
                )
            message = (
                error.details.message
                if isinstance(error, GraphNetworkError)
                else str(error)
            )
            return AccessPackageGateResult(
                message or "Could not verify target users before access package changes.",
                ordered_for_results,
            )
        if live.id.casefold() != object_id.casefold():
            return AccessPackageGateResult(
                "A target user's object ID changed before execution.",
                ordered_for_results,
            )
        refreshed.append(
            (
                frozen.object_id.casefold(),
                live.user_principal_name or frozen.user_principal_name,
                live.display_name or frozen.display_name,
            )
        )

    catalog_rows, complete = fetch_all_access_package_catalog_rows(client)
    if not complete:
        return AccessPackageGateResult(
            "Access Package catalog read was incomplete before execution.",
            ordered_for_results,
        )
    packages_by_id = {
        row.package.access_package_id.casefold(): row for row in catalog_rows
    }
    policies_by_key: dict[tuple[str, str], object] = {}
    for row in catalog_rows:
        for policy in row.policies:
            policies_by_key[
                (row.package.access_package_id.casefold(), policy.policy_id.casefold())
            ] = policy

    for item in scope.assign_items:
        row = packages_by_id.get(item.access_package_id.casefold())
        if row is None:
            return AccessPackageGateResult(
                f"Access Package {item.display_name} is no longer available.",
                ordered_for_results,
            )
        policy = policies_by_key.get(
            (item.access_package_id.casefold(), item.assignment_policy_id.casefold())
        )
        if policy is None:
            return AccessPackageGateResult(
                f"Assignment policy {item.policy_display_name} is no longer available.",
                ordered_for_results,
            )
        if policy.access_package_id.casefold() != item.access_package_id.casefold():
            return AccessPackageGateResult(
                "An assignment policy no longer belongs to the selected package.",
                ordered_for_results,
            )
        kind = classify_assignment_policy(policy.policy_record)
        if kind is not AccessPackagePolicyKind.DIRECT_ASSIGNMENT:
            return AccessPackageGateResult(
                f"Policy “{item.policy_display_name}” can no longer be assigned directly.",
                ordered_for_results,
            )

    for item in scope.remove_items:
        if item.access_package_id.casefold() not in packages_by_id:
            return AccessPackageGateResult(
                f"Access Package {item.display_name} is no longer available.",
                ordered_for_results,
            )

    for frozen in scope.targets:
        for remove_row in remove_assignments_for_user(scope, frozen.object_id):
            delivered, ok, _err = discover_delivered_assignments_for_user(
                client,
                frozen.object_id,
            )
            if not ok:
                return AccessPackageGateResult(
                    "Current Access Package assignments could not be verified before execution.",
                    ordered_for_results,
                )
            match = next(
                (
                    row
                    for row in delivered
                    if row.assignment_id == remove_row.assignment_id
                ),
                None,
            )
            if match is None:
                return AccessPackageGateResult(
                    "A frozen Access Package removal no longer matches live assignments. "
                    "No access package changes were made.",
                    ordered_for_results,
                )
            if match.access_package_id.casefold() != remove_row.access_package_id.casefold():
                return AccessPackageGateResult(
                    "A frozen Access Package removal no longer matches the expected package.",
                    ordered_for_results,
                )
            if remove_row.object_id.casefold() != frozen.object_id.casefold():
                return AccessPackageGateResult(
                    "A frozen Access Package removal no longer matches the expected user.",
                    ordered_for_results,
                )

    return AccessPackageGateResult(
        None,
        ordered_targets,
        tuple(refreshed),
    )
