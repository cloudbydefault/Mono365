"""Execute frozen manage access packages scope."""

from __future__ import annotations

from mono365.actions.access_package_management import (
    AccessPackageManagementScope,
    remove_assignments_for_user,
)
from mono365.actions.access_package_management_gate import run_access_package_global_gate
from mono365.actions.operations_access_package_management import (
    execute_assign_access_package,
    execute_remove_frozen_access_package,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers


def execute_manage_access_packages_scope(
    targets: tuple[ActionTarget, ...],
    scope: AccessPackageManagementScope,
    mutation: GraphMutationClient,
    users: GraphUsers,
    client: GraphClient,
    *,
    session_tenant_id: str,
    granted_capabilities: frozenset[GraphCapability],
) -> tuple[ActionTargetResult, ...]:
    gate = run_access_package_global_gate(
        scope,
        targets,
        users,
        client,
        session_tenant_id=session_tenant_id,
        granted_capabilities=granted_capabilities,
    )
    if gate.block_message is not None:
        return _blocked_scope_all(gate.ordered_targets, scope, gate.block_message)

    eligible_ids = {(target.object_id or "").casefold() for target in targets}
    target_by_id = {
        (target.object_id or "").casefold(): target for target in gate.ordered_targets
    }
    results: list[ActionTargetResult] = []
    for item in scope.assign_items:
        for frozen in scope.targets:
            if frozen.object_id.casefold() not in eligible_ids:
                continue
            action_target = target_by_id[frozen.object_id.casefold()]
            results.append(
                execute_assign_access_package(
                    action_target,
                    item,
                    mutation,
                    client,
                )
            )
    for remove_item in scope.remove_items:
        for frozen in scope.targets:
            if frozen.object_id.casefold() not in eligible_ids:
                continue
            action_target = target_by_id[frozen.object_id.casefold()]
            frozen_remove = next(
                (
                    row
                    for row in remove_assignments_for_user(scope, frozen.object_id)
                    if row.access_package_id.casefold()
                    == remove_item.access_package_id.casefold()
                ),
                None,
            )
            results.append(
                execute_remove_frozen_access_package(
                    action_target,
                    frozen_remove,
                    remove_item.display_name,
                    remove_item.access_package_id,
                    mutation,
                    client,
                )
            )
    return tuple(results)


def _blocked_scope_all(
    targets: tuple[ActionTarget, ...],
    scope: AccessPackageManagementScope,
    message: str,
) -> tuple[ActionTargetResult, ...]:
    from mono365.actions.access_package_management import (
        AccessPackageChangeKind,
        operation_step_label,
        requested_change_label,
    )

    results: list[ActionTargetResult] = []
    for item in scope.assign_items:
        label = requested_change_label(
            AccessPackageChangeKind.ASSIGN,
            package_name=item.display_name,
            package_id=item.access_package_id,
            policy_name=item.policy_display_name,
            policy_id=item.assignment_policy_id,
        )
        step = operation_step_label(
            AccessPackageChangeKind.ASSIGN,
            package_name=item.display_name,
        )
        for target in targets:
            results.append(
                ActionTargetResult(
                    target=target,
                    outcome=TargetOutcome.BLOCKED,
                    verification=VerificationState.NOT_APPLICABLE,
                    requested_change=label,
                    step_label=step,
                    safe_error=message,
                )
            )
    for item in scope.remove_items:
        label = requested_change_label(
            AccessPackageChangeKind.REMOVE,
            package_name=item.display_name,
            package_id=item.access_package_id,
        )
        step = operation_step_label(
            AccessPackageChangeKind.REMOVE,
            package_name=item.display_name,
        )
        for target in targets:
            results.append(
                ActionTargetResult(
                    target=target,
                    outcome=TargetOutcome.BLOCKED,
                    verification=VerificationState.NOT_APPLICABLE,
                    requested_change=label,
                    step_label=step,
                    safe_error=message,
                )
            )
    return tuple(results)
