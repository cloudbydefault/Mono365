"""Composite offboarding workflow execution."""

from __future__ import annotations

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_policy import external_revoke_skip_message, is_external_user
from mono365.actions.operations import execute_disable_user, execute_revoke_sessions
from mono365.actions.operations_offboarding import (
    execute_remove_direct_licenses,
    execute_remove_group_membership,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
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
        if inventory is None or not inventory.groups_discovery_complete:
            results.append(
                _blocked_cleanup(
                    target,
                    "Remove direct group memberships",
                    "Group discovery was incomplete; no membership changes were made.",
                )
            )
        else:
            for group in inventory.groups:
                if group.action is not GroupMembershipAction.REMOVABLE:
                    continue
                results.append(
                    execute_remove_group_membership(
                        target,
                        mutation,
                        client,
                        group_id=group.group_id,
                        group_display_name=group.display_name,
                    )
                )

    if options.remove_direct_licenses:
        if inventory is None or not inventory.licenses_discovery_complete:
            results.append(
                _blocked_cleanup(
                    target,
                    "Remove direct licenses",
                    "License discovery was incomplete; no license changes were made.",
                )
            )
        else:
            direct = [
                item
                for item in inventory.licenses
                if item.assignment.casefold() == "direct"
            ]
            if direct:
                results.append(
                    execute_remove_direct_licenses(
                        target,
                        mutation,
                        client,
                        sku_ids=tuple(item.sku_id for item in direct),
                        sku_labels=tuple(item.display_name for item in direct),
                    )
                )
            else:
                results.append(
                    ActionTargetResult(
                        target=target,
                        outcome=TargetOutcome.NO_CHANGE,
                        verification=VerificationState.NOT_APPLICABLE,
                        requested_change="Remove direct licenses",
                    )
                )

    return tuple(results)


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
