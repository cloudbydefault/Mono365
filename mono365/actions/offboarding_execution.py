"""Composite offboarding workflow execution."""

from __future__ import annotations

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_group_scope import GroupExecutionScope, GroupRemovalKind
from mono365.actions.offboarding_inventory import ExchangeGroupKind, OffboardingUserInventory
from mono365.actions.operations_offboarding_role_assignable import (
    execute_remove_role_assignable_group_membership,
)
from mono365.actions.offboarding_policy import external_revoke_skip_message, is_external_user
from mono365.actions.operations import execute_disable_user, execute_revoke_sessions
from mono365.actions.operations_offboarding import (
    execute_remove_direct_licenses,
    execute_remove_group_membership,
)
from mono365.actions.operations_offboarding_advanced import (
    execute_remove_access_package,
    execute_remove_direct_directory_role,
    execute_remove_eligible_directory_role,
    execute_remove_enterprise_app,
    execute_remove_manager,
)
from mono365.actions.operations_offboarding_exchange import (
    execute_remove_exchange_group_membership,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.client import GraphClient
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers


def execute_offboard_user(
    target: ActionTarget,
    mutation: GraphMutationClient,
    users: GraphUsers,
    client: GraphClient,
    *,
    options: OffboardingOptions,
    inventory: OffboardingUserInventory | None,
    group_scope: GroupExecutionScope | None = None,
    exchange: ExchangeSessionService | None = None,
) -> tuple[ActionTargetResult, ...]:
    results: list[ActionTargetResult] = []
    if target.live_user is not None and target.live_user.account_enabled is False:
        results.append(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change="Disable account",
                pre_state="Disabled",
                safe_error="Already disabled",
            )
        )
    else:
        results.append(
            execute_disable_user(
                target,
                mutation,
                users,
                requested_change="Disable account",
                pre_state_enabled="Enabled",
            )
        )

    if is_external_user(target.live_user):
        results.append(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SKIPPED,
                verification=VerificationState.NOT_APPLICABLE,
                safe_error=external_revoke_skip_message(target.live_user),
                requested_change="Revoke sign-in sessions",
                pre_state="Sessions active",
            )
        )
    else:
        results.append(
            execute_revoke_sessions(
                target,
                mutation,
                requested_change="Revoke sign-in sessions",
            )
        )

    if options.remove_direct_groups:
        results.extend(
            _run_standard_graph_cleanup(target, mutation, client, inventory, group_scope)
        )
        results.extend(
            _run_exchange_group_cleanup(
                target,
                inventory,
                group_scope,
                exchange,
            )
        )
    if options.remove_manager:
        results.extend(_run_manager_cleanup(target, mutation, client, inventory))
    if options.remove_enterprise_app_assignments:
        results.extend(_run_enterprise_app_cleanup(target, mutation, client, inventory))
    if options.remove_access_package_assignments:
        results.extend(_run_access_package_cleanup(target, mutation, client, inventory))
    if options.remove_direct_licenses:
        results.extend(_run_license_cleanup(target, mutation, client, inventory))
    if options.remove_direct_groups:
        results.extend(
            _run_role_assignable_cleanup(target, mutation, client, inventory, group_scope)
        )
    if options.remove_direct_directory_roles:
        results.extend(_run_direct_role_cleanup(target, mutation, client, inventory))
    if options.remove_eligible_directory_roles:
        results.extend(_run_eligible_role_cleanup(target, mutation, client, inventory))

    return tuple(results)


def _run_standard_graph_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
    group_scope: GroupExecutionScope | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.groups_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove direct group memberships",
                "Group discovery was incomplete; no membership changes were made.",
            )
        ]
    if group_scope is None or target.object_id is None:
        return []
    results: list[ActionTargetResult] = []
    for removal in group_scope.removals_for_user_kind(
        target.object_id, GroupRemovalKind.STANDARD
    ):
        results.append(
            execute_remove_group_membership(
                target,
                mutation,
                client,
                group_id=removal.group_id,
                group_display_name=removal.group_display_name,
            )
        )
    return results


def _run_exchange_group_cleanup(
    target: ActionTarget,
    inventory: OffboardingUserInventory | None,
    group_scope: GroupExecutionScope | None,
    exchange: ExchangeSessionService | None,
) -> list[ActionTargetResult]:
    if inventory is None or group_scope is None or target.object_id is None:
        return []
    if exchange is None:
        return []
    results: list[ActionTargetResult] = []
    group_kind_by_id = {
        group.group_id: group.exchange_group_kind for group in inventory.groups
    }
    for removal in group_scope.removals_for_user_kind(
        target.object_id, GroupRemovalKind.EXCHANGE
    ):
        results.append(
            execute_remove_exchange_group_membership(
                target,
                exchange,
                frozen_graph_group_id=removal.group_id,
                group_display_name=removal.group_display_name,
                exchange_identity=removal.exchange_identity,
                primary_smtp=removal.primary_smtp_address,
                exchange_group_kind=group_kind_by_id.get(
                    removal.group_id, ExchangeGroupKind.DISTRIBUTION
                ),
                frozen_tenant_id=group_scope.frozen_tenant_id,
                user_object_id=target.object_id,
                user_upn=removal.target_upn or target.user_principal_name,
            )
        )
    return results


def _run_role_assignable_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
    group_scope: GroupExecutionScope | None,
) -> list[ActionTargetResult]:
    if inventory is None or group_scope is None or target.object_id is None:
        return []
    results: list[ActionTargetResult] = []
    for removal in group_scope.removals_for_user_kind(
        target.object_id, GroupRemovalKind.ROLE_ASSIGNABLE
    ):
        results.append(
            execute_remove_role_assignable_group_membership(
                target,
                mutation,
                client,
                group_id=removal.group_id,
                group_display_name=removal.group_display_name,
            )
        )
    return results


def _run_manager_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.manager_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove manager",
                "Manager discovery was incomplete; no manager change was made.",
            )
        ]
    return [
        execute_remove_manager(
            target,
            mutation,
            client,
            manager=inventory.manager,
            manager_discovery_complete=inventory.manager_discovery_complete,
        )
    ]


def _run_enterprise_app_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.enterprise_apps_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove Enterprise App assignments",
                "Enterprise app discovery was incomplete; no app changes were made.",
            )
        ]
    return [
        execute_remove_enterprise_app(target, mutation, client, assignment=item)
        for item in inventory.direct_enterprise_apps
    ]


def _run_access_package_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.access_packages_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove Access Package assignments",
                "Access Package discovery was incomplete; no package changes were made.",
            )
        ]
    return [
        execute_remove_access_package(target, mutation, client, assignment=item)
        for item in inventory.access_packages
    ]


def _run_license_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.licenses_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove direct licenses",
                "License discovery was incomplete; no license changes were made.",
            )
        ]
    direct = [
        item for item in inventory.licenses if item.assignment.casefold() == "direct"
    ]
    if not direct:
        return [
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change="Remove direct licenses",
            )
        ]
    return [
        execute_remove_direct_licenses(
            target,
            mutation,
            client,
            sku_ids=tuple(item.sku_id for item in direct),
            sku_labels=tuple(item.display_name for item in direct),
        )
    ]


def _run_direct_role_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.direct_roles_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove direct directory roles",
                "Directory role discovery was incomplete; no role changes were made.",
            )
        ]
    return [
        execute_remove_direct_directory_role(
            target, mutation, client, assignment=item
        )
        for item in inventory.direct_directory_roles
    ]


def _run_eligible_role_cleanup(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    inventory: OffboardingUserInventory | None,
) -> list[ActionTargetResult]:
    if inventory is None or not inventory.eligible_roles_discovery_complete:
        return [
            _blocked_cleanup(
                target,
                "Remove eligible directory roles",
                "PIM eligibility discovery was incomplete; no eligibility changes were made.",
            )
        ]
    return [
        execute_remove_eligible_directory_role(
            target, mutation, client, assignment=item
        )
        for item in inventory.eligible_directory_roles
    ]


def _blocked_cleanup(
    target: ActionTarget,
    requested_change: str,
    message: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        requested_change=requested_change,
    )
