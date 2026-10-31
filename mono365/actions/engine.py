"""Domain action engine: plan, preflight, preview, execute."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from mono365.actions.credential_policy import (
    SYNCED_PASSWORD_WRITEBACK_WARNING,
    password_current_state,
    reset_password_block_reason,
    tap_block_reason,
)
from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_DELETE_USERS,
    ACTION_DISABLE_USERS,
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
    capabilities_for_action,
)
from mono365.actions.group_membership_copy import (
    GroupMembershipCopyScope,
    capabilities_for_copy_scope,
)
from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
from mono365.actions.group_membership_management import (
    GroupMembershipManagementScope,
    capabilities_for_management_scope,
)
from mono365.actions.group_management_preview import format_target_preview_current
from mono365.actions.access_package_management import (
    AccessPackageManagementScope,
    capabilities_for_access_package_scope,
)
from mono365.actions.access_package_management_execution import (
    execute_manage_access_packages_scope,
)
from mono365.actions.autopilot_deregistration import (
    AutopilotDeregistrationScope,
    current_state_label,
    device_display_name,
    planned_change_label,
)
from mono365.actions.autopilot_deregistration_execution import (
    execute_deregister_autopilot_scope,
)
from mono365.actions.intune_device_delete import (
    IntuneDeviceDeleteScope,
    current_state_label as intune_current_state_label,
    device_display_name as intune_device_display_name,
    planned_change_label as intune_planned_change_label,
    target_warnings as intune_target_warnings,
)
from mono365.actions.intune_device_delete_execution import (
    execute_delete_intune_devices_scope,
    no_change_already_removed as intune_no_change_already_removed,
)
from mono365.actions.distribution_group_delegation import DistributionGroupDelegationScope
from mono365.actions.distribution_group_delegation_execution import (
    execute_distribution_group_delegation_scope,
)
from mono365.actions.distribution_group_delegation_preview import plan_targets_for_dl_scope
from mono365.actions.distribution_list_membership import DistributionListMembershipScope
from mono365.actions.distribution_list_membership_execution import (
    execute_distribution_list_membership_scope,
)
from mono365.actions.distribution_list_membership_preview import (
    plan_targets_for_dl_membership_scope,
)
from mono365.actions.shared_mailbox_delegation import SharedMailboxDelegationScope
from mono365.actions.shared_mailbox_delegation_execution import (
    execute_shared_mailbox_delegation_scope,
)
from mono365.actions.shared_mailbox_delegation_preview import plan_targets_for_scope
from mono365.actions.access_package_management_preview import (
    format_target_preview_current as format_access_package_target_preview_current,
)
from mono365.actions.group_membership_management_execution import (
    execute_manage_group_memberships_scope,
)
from mono365.actions.offboarding_config import (
    OffboardingOptions,
    validate_offboarding_execution,
)
from mono365.actions.offboarding_execution import execute_offboard_user
from mono365.actions.offboarding_inventory import OffboardingInventory
from mono365.actions.offboarding_policy import (
    is_external_user,
    offboard_self_block_reason,
)
from mono365.actions.user_delete_policy import (
    delete_user_block_reason,
    delete_user_pre_state,
    user_type_label,
)
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.client import GraphClient
from mono365.actions.ephemeral import EphemeralCredential
from mono365.actions.operations import execute_disable_user, execute_revoke_sessions
from mono365.actions.operations_delete_users import execute_delete_user
from mono365.actions.operations_credentials import (
    execute_create_tap,
    execute_reset_password,
)
from mono365.graph.auth_operations import GraphAuthOperations
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
    new_operation_id,
)
from mono365.actions.registry import ActionRegistry
from mono365.actions.tap_config import TapOptions
from mono365.actions.resolution import resolve_manual_users
from mono365.actions.user_policy import revoke_sessions_block_reason
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import GraphDevices
from mono365.graph.models import (
    GraphSession,
    LiveAutopilotDevice,
    LiveManagedDevice,
    LiveTargetResolution,
    LiveUser,
    ResolutionStatus,
)
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.resolver import LiveTargetResolver
from mono365.graph.users import GraphUsers
from mono365.targets.models import TargetIdentity, TargetType


class ActionEngine:
    def __init__(
        self,
        registry: ActionRegistry,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._registry = registry
        self._clock = clock or datetime.now

    def create_plan(
        self,
        action_id: str,
        session: GraphSession,
    ) -> ActionPlan:
        definition = self._registry.get(action_id)
        if session.operator is None:
            raise ValueError("Operator identity is required for actions.")
        if not session.allows_production_actions:
            raise ValueError("Production actions require deployment authentication.")
        return ActionPlan(
            operation_id=new_operation_id(),
            action_id=definition.action_id,
            action_label=definition.label,
            tenant_id=session.tenant_id,
            operator=session.operator,
            created_at=self._clock(),
            targets=(),
            risk_level=definition.risk_level,
            status=ActionStatus.DRAFT,
            required_capabilities=capabilities_for_action(action_id),
        )

    def create_group_copy_plan(
        self,
        session: GraphSession,
        scope: GroupMembershipCopyScope,
        target_live: LiveUser,
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_COPY_GROUP_MEMBERSHIPS, session)
        count = len(scope.groups)
        target = ActionTarget(
            target_type="user",
            object_id=scope.target_object_id,
            display_name=scope.target_display_name,
            user_principal_name=scope.target_user_principal_name,
            origin=ActionTargetOrigin.TOOL_LIVE,
            live_user=target_live,
        )
        plan_target = ActionPlanTarget(
            target=target,
            eligibility=TargetEligibility.ELIGIBLE,
            live_state="Resolved",
            current_state=f"Missing {count} selected direct memberships",
            planned_change=f"Add {count} group memberships from {scope.source_display_name}",
        )
        return (
            plan.with_targets((plan_target,))
            .with_required_capabilities(capabilities_for_copy_scope(scope))
            .with_status(ActionStatus.DRAFT)
        )

    def create_manage_group_memberships_plan(
        self,
        session: GraphSession,
        scope: GroupMembershipManagementScope,
        live_users: dict[str, LiveUser],
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_MANAGE_GROUP_MEMBERSHIPS, session)
        add_count = len(scope.add_items)
        remove_count = len(scope.remove_items)
        preview_by_id = {
            value.object_id.casefold(): value for value in scope.target_previews
        }
        preview_targets: list[ActionPlanTarget] = []
        for user in scope.targets:
            live = live_users.get(user.object_id.casefold())
            target = ActionTarget(
                target_type="user",
                object_id=user.object_id,
                display_name=user.display_name,
                user_principal_name=user.user_principal_name,
                origin=ActionTargetOrigin.SNAPSHOT,
                live_user=live,
            )
            user_preview = preview_by_id.get(user.object_id.casefold())
            current_state = (
                format_target_preview_current(user_preview)
                if user_preview is not None
                else "Membership state resolved at preview"
            )
            preview_targets.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state="Resolved" if live is not None else "Unresolved",
                    current_state=current_state,
                    planned_change=(
                        f"Add {add_count} groups · Remove {remove_count} groups"
                    ),
                )
            )
        return (
            plan.with_targets(tuple(preview_targets))
            .with_required_capabilities(capabilities_for_management_scope(scope))
            .with_status(ActionStatus.DRAFT)
        )

    def create_manage_access_packages_plan(
        self,
        session: GraphSession,
        scope: AccessPackageManagementScope,
        live_users: dict[str, LiveUser],
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_MANAGE_ACCESS_PACKAGES, session)
        assign_count = len(scope.assign_items)
        remove_count = len(scope.remove_items)
        preview_by_id = {
            value.object_id.casefold(): value for value in scope.target_previews
        }
        preview_targets: list[ActionPlanTarget] = []
        for user in scope.targets:
            live = live_users.get(user.object_id.casefold())
            target = ActionTarget(
                target_type="user",
                object_id=user.object_id,
                display_name=user.display_name,
                user_principal_name=user.user_principal_name,
                origin=ActionTargetOrigin.SNAPSHOT,
                live_user=live,
            )
            user_preview = preview_by_id.get(user.object_id.casefold())
            current_state = (
                format_access_package_target_preview_current(user_preview)
                if user_preview is not None
                else "Access package state resolved at preview"
            )
            if user_preview is not None and (
                user_preview.assign_missing + user_preview.remove_assigned == 0
            ):
                eligibility = TargetEligibility.NO_CHANGE
            else:
                eligibility = TargetEligibility.ELIGIBLE
            preview_targets.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=eligibility,
                    live_state="Resolved" if live is not None else "Unresolved",
                    current_state=current_state,
                    planned_change=(
                        f"Assign {assign_count} packages · Remove {remove_count} packages"
                    ),
                )
            )
        return (
            plan.with_targets(tuple(preview_targets))
            .with_required_capabilities(capabilities_for_access_package_scope(scope))
            .with_status(ActionStatus.DRAFT)
        )

    def create_deregister_autopilot_plan(
        self,
        session: GraphSession,
        scope: AutopilotDeregistrationScope,
        live_devices: dict[str, LiveAutopilotDevice],
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_DEREGISTER_AUTOPILOT_DEVICES, session)
        preview_targets: list[ActionPlanTarget] = []
        for device in scope.devices:
            live = live_devices.get(device.autopilot_id.casefold())
            target = ActionTarget(
                target_type="device",
                object_id=device.autopilot_id,
                display_name=device_display_name(device),
                user_principal_name=None,
                origin=ActionTargetOrigin.TOOL_LIVE,
                serial_number=device.serial_number,
                device_name=device.model or device.serial_number,
                live_device=live,
            )
            preview_targets.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state="Resolved" if live is not None else "Unresolved",
                    current_state=current_state_label(device),
                    planned_change=planned_change_label(device),
                )
            )
        for gone in scope.already_deregistered:
            target = ActionTarget(
                target_type="device",
                object_id=gone.autopilot_id,
                display_name=gone.serial_number or "Autopilot device",
                user_principal_name=None,
                origin=ActionTargetOrigin.TOOL_LIVE,
                serial_number=gone.serial_number or None,
                device_name=gone.serial_number or None,
                live_device=None,
            )
            preview_targets.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.NO_CHANGE,
                    live_state="Already deregistered",
                    current_state="Already deregistered",
                    planned_change="No change",
                )
            )
        return plan.with_targets(tuple(preview_targets)).with_status(ActionStatus.DRAFT)

    def create_delete_intune_devices_plan(
        self,
        session: GraphSession,
        scope: IntuneDeviceDeleteScope,
        live_devices: dict[str, LiveManagedDevice],
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_DELETE_INTUNE_DEVICES, session)
        preview_targets: list[ActionPlanTarget] = []
        for device in scope.devices:
            live = live_devices.get(device.managed_device_id.casefold())
            target = ActionTarget(
                target_type="device",
                object_id=device.managed_device_id,
                display_name=intune_device_display_name(device),
                user_principal_name=None,
                origin=ActionTargetOrigin.TOOL_LIVE,
                serial_number=device.serial_number,
                device_name=device.device_name,
                live_device=live,
            )
            preview_targets.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state="Resolved" if live is not None else "Unresolved",
                    current_state=intune_current_state_label(device),
                    planned_change=intune_planned_change_label(device),
                    warnings=intune_target_warnings(device),
                )
            )
        for gone in scope.already_removed:
            target = ActionTarget(
                target_type="device",
                object_id=gone.managed_device_id,
                display_name=gone.device_name or gone.serial_number or "Intune device",
                user_principal_name=None,
                origin=ActionTargetOrigin.TOOL_LIVE,
                serial_number=gone.serial_number or None,
                device_name=gone.device_name,
                live_device=None,
            )
            preview_targets.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.NO_CHANGE,
                    live_state="Already removed from Intune",
                    current_state="Already removed from Intune",
                    planned_change="No change",
                )
            )
        return plan.with_targets(tuple(preview_targets)).with_status(ActionStatus.DRAFT)

    def create_shared_mailbox_permissions_plan(
        self,
        session: GraphSession,
        scope: SharedMailboxDelegationScope,
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS, session)
        preview_targets = plan_targets_for_scope(scope)
        return plan.with_targets(preview_targets).with_status(ActionStatus.DRAFT)

    def create_distribution_list_permissions_plan(
        self,
        session: GraphSession,
        scope: DistributionGroupDelegationScope,
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS, session)
        preview_targets = plan_targets_for_dl_scope(scope)
        return plan.with_targets(preview_targets).with_status(ActionStatus.DRAFT)

    def create_distribution_list_members_plan(
        self,
        session: GraphSession,
        scope: DistributionListMembershipScope,
    ) -> ActionPlan:
        plan = self.create_plan(ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS, session)
        preview_targets = plan_targets_for_dl_membership_scope(scope)
        return plan.with_targets(preview_targets).with_status(ActionStatus.DRAFT)

    def add_manual_targets(
        self,
        plan: ActionPlan,
        identifiers: tuple[str, ...],
        users: GraphUsers,
    ) -> ActionPlan:
        targets = resolve_manual_users(identifiers, users)
        merged = _merge_targets(plan.targets, _plan_targets_from_action_targets(targets))
        return plan.with_targets(merged).with_status(ActionStatus.DRAFT)

    def replace_assisted_target(
        self,
        plan: ActionPlan,
        *,
        input_token: str,
        resolved: ActionTarget,
    ) -> ActionPlan:
        token_key = input_token.casefold()
        updated: list[ActionPlanTarget] = []
        replaced = False
        for item in plan.targets:
            target = item.target
            if (
                not replaced
                and target.input_token
                and target.input_token.casefold() == token_key
                and target.origin is ActionTargetOrigin.MANUAL_LIVE
                and not target.is_resolved
            ):
                updated.append(
                    ActionPlanTarget(
                        target=resolved,
                        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                        live_state="Resolved",
                        current_state="—",
                        planned_change="—",
                        block_reason=None,
                    )
                )
                replaced = True
            else:
                updated.append(item)
        if not replaced:
            raise ValueError("Unresolved manual target was not found in the action plan.")
        return plan.with_targets(tuple(updated)).with_status(ActionStatus.DRAFT)

    def add_snapshot_targets(
        self,
        plan: ActionPlan,
        basket: tuple[TargetIdentity, ...],
        resolver: LiveTargetResolver,
    ) -> ActionPlan:
        action_targets: list[ActionTarget] = []
        for item in basket:
            if item.target_type is not TargetType.USER:
                action_targets.append(
                    ActionTarget(
                        target_type="user",
                        object_id=None,
                        display_name=item.display_name,
                        user_principal_name=item.identifier,
                        origin=ActionTargetOrigin.SNAPSHOT,
                        snapshot_target=item,
                        resolution_error="Only user targets are supported for this action.",
                    )
                )
                continue
            resolution = resolver.resolve(item)
            action_targets.append(_action_target_from_resolution(item, resolution))
        merged = _merge_targets(
            plan.targets,
            _plan_targets_from_action_targets(tuple(action_targets)),
        )
        return plan.with_targets(merged).with_status(ActionStatus.DRAFT)

    def run_preflight(
        self,
        plan: ActionPlan,
        session: GraphSession,
        *,
        users: GraphUsers | None = None,
        graph_client: GraphClient | None = None,
    ) -> tuple[ActionPlan, ActionPreflight]:
        if not session.allows_production_actions:
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="PowerShell test sign-in cannot run production actions.",
                missing_capabilities=plan.required_capabilities,
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        if session.tenant_id.casefold() != plan.tenant_id.casefold():
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Authenticated tenant does not match the action plan.",
                missing_capabilities=frozenset(),
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        missing = plan.required_capabilities - session.granted_capabilities
        working_plan = plan
        if users is not None and plan.action_id == ACTION_DISABLE_USERS:
            working_plan = _refresh_disable_state(plan, users)
        if users is not None and plan.action_id == ACTION_DELETE_USERS:
            working_plan = _refresh_delete_user_state(
                plan,
                users,
                graph_client=graph_client,
                granted_capabilities=session.granted_capabilities,
                operator_object_id=(
                    session.operator.object_id if session.operator else ""
                ),
            )
        preview_targets = _preview_targets(working_plan, session, missing)
        plan = plan.with_targets(preview_targets)
        if missing:
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Required action permissions are not available.",
                missing_capabilities=missing,
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        if not preview_targets:
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Add at least one target.",
                missing_capabilities=frozenset(),
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        allowed = {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
        if plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
            allowed.add(TargetEligibility.BLOCKED_CONFLICT)
        if any(item.eligibility not in allowed for item in preview_targets):
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Resolve or remove blocked targets before continuing.",
                missing_capabilities=frozenset(),
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        preflight = ActionPreflight(
            ready_for_preview=True,
            blocked_reason=None,
            missing_capabilities=frozenset(),
        )
        return plan.with_status(ActionStatus.PREVIEW_READY), preflight

    def mark_confirmed(self, plan: ActionPlan) -> ActionPlan:
        if plan.status is not ActionStatus.PREVIEW_READY:
            raise ValueError("Plan must be preview-ready before confirmation.")
        return plan.with_confirmed()

    def execute(
        self,
        plan: ActionPlan,
        session: GraphSession,
        mutation: GraphMutationClient,
        users: GraphUsers,
        *,
        auth_ops: GraphAuthOperations | None = None,
        password_reset_by_target: dict[str, str] | None = None,
        tap_options: TapOptions | None = None,
        offboarding_options: OffboardingOptions | None = None,
        offboarding_inventory: OffboardingInventory | None = None,
        graph_client: GraphClient | None = None,
        exchange: ExchangeSessionService | None = None,
        group_copy_scope: GroupMembershipCopyScope | None = None,
        group_management_scope: GroupMembershipManagementScope | None = None,
        access_package_management_scope: AccessPackageManagementScope | None = None,
        autopilot_deregistration_scope: AutopilotDeregistrationScope | None = None,
        intune_device_delete_scope: IntuneDeviceDeleteScope | None = None,
        shared_mailbox_delegation_scope: SharedMailboxDelegationScope | None = None,
        distribution_group_delegation_scope: DistributionGroupDelegationScope | None = None,
        distribution_list_membership_scope: DistributionListMembershipScope | None = None,
        graph_generation: int = 0,
    ) -> tuple[ActionPlan, ActionExecutionResult, tuple[EphemeralCredential, ...]]:
        if plan.execution_started:
            if plan.status is not ActionStatus.EXECUTING:
                raise ValueError("This operation has already finished.")
            running = plan
        elif not plan.execute_allowed:
            raise ValueError("Plan is not eligible for execution.")
        elif (
            plan.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS
            and group_management_scope is None
        ):
            raise ValueError("Manage group memberships scope is missing for execution.")
        elif (
            plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES
            and access_package_management_scope is None
        ):
            raise ValueError("Manage access packages scope is missing for execution.")
        elif (
            plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES
            and autopilot_deregistration_scope is None
        ):
            raise ValueError("Autopilot deregistration scope is missing for execution.")
        elif (
            plan.action_id == ACTION_DELETE_INTUNE_DEVICES
            and intune_device_delete_scope is None
        ):
            raise ValueError("Intune device delete scope is missing for execution.")
        elif (
            plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS
            and shared_mailbox_delegation_scope is None
        ):
            raise ValueError(
                "Shared mailbox delegation scope is missing for execution."
            )
        elif (
            plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS
            and distribution_group_delegation_scope is None
        ):
            raise ValueError(
                "Distribution list delegation scope is missing for execution."
            )
        elif (
            plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS
            and distribution_list_membership_scope is None
        ):
            raise ValueError(
                "Distribution list membership scope is missing for execution."
            )
        else:
            running = plan.with_execution_started()
        if session.tenant_id.casefold() != plan.tenant_id.casefold():
            raise ValueError("Tenant mismatch.")
        if not session.allows_production_actions:
            raise ValueError("Production actions require deployment authentication.")
        missing = plan.required_capabilities - session.granted_capabilities
        if missing:
            raise ValueError("Missing action permissions.")

        if auth_ops is None:
            raise ValueError("Authentication operation client is required.")
        if running.action_id == ACTION_OFFBOARD_USERS:
            if offboarding_options is None:
                raise ValueError("Offboarding options are missing for execution.")
            validate_offboarding_execution(offboarding_options, offboarding_inventory)
        results: list[ActionTargetResult] = []
        credentials: list[EphemeralCredential] = []
        if running.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            if access_package_management_scope is None:
                raise ValueError("Manage access packages scope is missing.")
            if graph_client is None:
                raise ValueError("Graph client is required for manage access packages.")
            if any(
                item.eligibility
                not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
                for item in running.targets
            ):
                raise ValueError("Plan is not eligible for execution.")
            execution_targets = tuple(item.target for item in running.targets)
            results.extend(
                execute_manage_access_packages_scope(
                    execution_targets,
                    access_package_management_scope,
                    mutation,
                    users,
                    graph_client,
                    session_tenant_id=session.tenant_id,
                    granted_capabilities=session.granted_capabilities,
                )
            )
        elif running.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            if autopilot_deregistration_scope is None:
                raise ValueError("Autopilot deregistration scope is missing.")
            if graph_client is None:
                raise ValueError("Graph client is required for Autopilot deregistration.")
            if any(
                item.eligibility
                not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
                for item in running.targets
            ):
                raise ValueError("Plan is not eligible for execution.")
            execution_targets = tuple(item.target for item in running.targets)
            results.extend(
                execute_deregister_autopilot_scope(
                    execution_targets,
                    autopilot_deregistration_scope,
                    mutation,
                    GraphDevices(graph_client),
                    session_tenant_id=session.tenant_id,
                    graph_generation=graph_generation,
                )
            )
        elif running.action_id == ACTION_DELETE_INTUNE_DEVICES:
            if intune_device_delete_scope is None:
                raise ValueError("Intune device delete scope is missing.")
            if graph_client is None:
                raise ValueError("Graph client is required for Intune device delete.")
            if any(
                item.eligibility
                not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
                for item in running.targets
            ):
                raise ValueError("Plan is not eligible for execution.")
            for item in running.targets:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    results.append(intune_no_change_already_removed(item.target))
            execution_targets = tuple(
                item.target
                for item in running.targets
                if item.eligibility is TargetEligibility.ELIGIBLE
            )
            if execution_targets:
                results.extend(
                    execute_delete_intune_devices_scope(
                        execution_targets,
                        intune_device_delete_scope,
                        mutation,
                        GraphDevices(graph_client),
                        session_tenant_id=session.tenant_id,
                        graph_generation=graph_generation,
                    )
                )
        elif running.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            if shared_mailbox_delegation_scope is None:
                raise ValueError("Shared mailbox delegation scope is missing.")
            if exchange is None:
                raise ValueError("Exchange session is required for shared mailbox permissions.")
            if any(
                item.eligibility
                not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
                for item in running.targets
            ):
                raise ValueError("Plan is not eligible for execution.")
            for item in running.targets:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.NO_CHANGE,
                            verification=VerificationState.NOT_APPLICABLE,
                            pre_state=item.current_state,
                            requested_change=item.planned_change,
                            step_label=item.planned_change,
                        )
                    )
            if shared_mailbox_delegation_scope.mutations:
                results.extend(
                    execute_shared_mailbox_delegation_scope(
                        shared_mailbox_delegation_scope,
                        exchange,
                        session_tenant_id=session.tenant_id,
                        graph_generation=graph_generation,
                    )
                )
        elif running.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS:
            if distribution_group_delegation_scope is None:
                raise ValueError("Distribution list delegation scope is missing.")
            if exchange is None:
                raise ValueError(
                    "Exchange session is required for distribution list permissions."
                )
            if any(
                item.eligibility
                not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
                for item in running.targets
            ):
                raise ValueError("Plan is not eligible for execution.")
            for item in running.targets:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.NO_CHANGE,
                            verification=VerificationState.NOT_APPLICABLE,
                            pre_state=item.current_state,
                            requested_change=item.planned_change,
                            step_label=item.planned_change,
                        )
                    )
            if distribution_group_delegation_scope.execution_steps:
                results.extend(
                    execute_distribution_group_delegation_scope(
                        distribution_group_delegation_scope,
                        exchange,
                        session_tenant_id=session.tenant_id,
                        graph_generation=graph_generation,
                    )
                )
        elif running.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
            if distribution_list_membership_scope is None:
                raise ValueError("Distribution list membership scope is missing.")
            if exchange is None:
                raise ValueError(
                    "Exchange session is required for distribution list members."
                )
            allowed = {
                TargetEligibility.ELIGIBLE,
                TargetEligibility.NO_CHANGE,
                TargetEligibility.BLOCKED_CONFLICT,
            }
            if any(item.eligibility not in allowed for item in running.targets):
                raise ValueError("Plan is not eligible for execution.")
            for item in running.targets:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.NO_CHANGE,
                            verification=VerificationState.NOT_APPLICABLE,
                            pre_state=item.current_state,
                            requested_change=item.planned_change,
                            step_label=item.planned_change,
                        )
                    )
                elif item.eligibility is TargetEligibility.BLOCKED_CONFLICT:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.BLOCKED,
                            verification=VerificationState.NOT_APPLICABLE,
                            pre_state=item.current_state,
                            requested_change=item.planned_change,
                            safe_error=item.block_reason,
                            step_label=item.planned_change,
                        )
                    )
            if distribution_list_membership_scope.mutations:
                results.extend(
                    execute_distribution_list_membership_scope(
                        distribution_list_membership_scope,
                        exchange,
                        session_tenant_id=session.tenant_id,
                        graph_generation=graph_generation,
                    )
                )
        elif running.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            if group_management_scope is None:
                raise ValueError("Manage group memberships scope is missing.")
            if graph_client is None:
                raise ValueError("Graph client is required for manage memberships.")
            for item in running.targets:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.NO_CHANGE,
                            verification=VerificationState.NOT_APPLICABLE,
                            pre_state=item.current_state,
                            requested_change=item.planned_change,
                        )
                    )
                    continue
                if item.eligibility is not TargetEligibility.ELIGIBLE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.BLOCKED,
                            verification=VerificationState.NOT_APPLICABLE,
                            safe_error=item.block_reason,
                        )
                    )
            eligible_targets = tuple(
                item.target
                for item in running.targets
                if item.eligibility is TargetEligibility.ELIGIBLE
            )
            if eligible_targets:
                results.extend(
                    execute_manage_group_memberships_scope(
                        eligible_targets,
                        group_management_scope,
                        mutation,
                        users,
                        graph_client,
                        session_tenant_id=session.tenant_id,
                        exchange=exchange,
                    )
                )
        else:
            for item in running.targets:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.NO_CHANGE,
                            verification=VerificationState.NOT_APPLICABLE,
                            pre_state=item.current_state,
                            requested_change=item.planned_change,
                        )
                    )
                    continue
                if item.eligibility is not TargetEligibility.ELIGIBLE:
                    results.append(
                        ActionTargetResult(
                            target=item.target,
                            outcome=TargetOutcome.BLOCKED,
                            verification=VerificationState.NOT_APPLICABLE,
                            safe_error=item.block_reason,
                        )
                    )
                    continue
                if running.action_id == ACTION_REVOKE_SESSIONS:
                    results.append(execute_revoke_sessions(item.target, mutation))
                elif running.action_id == ACTION_DISABLE_USERS:
                    results.append(execute_disable_user(item.target, mutation, users))
                elif running.action_id == ACTION_DELETE_USERS:
                    if graph_client is None:
                        raise ValueError("Graph client is required for delete users.")
                    block_reason = delete_user_block_reason(
                        item.target.live_user,
                        operator_object_id=(
                            session.operator.object_id if session.operator else ""
                        ),
                        target_object_id=item.target.object_id,
                        client=graph_client,
                        granted_capabilities=session.granted_capabilities,
                    )
                    if block_reason:
                        results.append(
                            ActionTargetResult(
                                target=item.target,
                                outcome=TargetOutcome.BLOCKED,
                                verification=VerificationState.NOT_APPLICABLE,
                                safe_error=block_reason,
                                requested_change=item.planned_change,
                            )
                        )
                        continue
                    execution_target = _refreshed_delete_target(
                        item.target,
                        users,
                    )
                    if isinstance(execution_target, ActionTargetResult):
                        results.append(execution_target)
                        continue
                    results.append(
                        execute_delete_user(execution_target, mutation, users)
                    )
                elif running.action_id == ACTION_RESET_PASSWORD:
                    object_id = item.target.object_id
                    if object_id is None or password_reset_by_target is None:
                        raise ValueError("Password reset secrets are missing for execution.")
                    new_password = password_reset_by_target.get(object_id)
                    if not new_password:
                        raise ValueError("Password reset secret missing for target.")
                    outcome = execute_reset_password(
                        item.target,
                        mutation,
                        auth_ops,
                        operation_id=running.operation_id,
                        new_password=new_password,
                    )
                    results.append(outcome.result)
                    if outcome.credential is not None:
                        credentials.append(outcome.credential)
                elif running.action_id == ACTION_CREATE_TAP:
                    if tap_options is None:
                        raise ValueError("Temporary Access Pass options are missing for execution.")
                    outcome = execute_create_tap(
                        item.target,
                        mutation,
                        operation_id=running.operation_id,
                        lifetime_minutes=tap_options.lifetime_minutes,
                        is_usable_once=tap_options.is_usable_once,
                    )
                    results.append(outcome.result)
                    if outcome.credential is not None:
                        credentials.append(outcome.credential)
                elif running.action_id == ACTION_OFFBOARD_USERS:
                    if offboarding_options is None:
                        raise ValueError("Offboarding options are missing for execution.")
                    if graph_client is None:
                        raise ValueError("Graph client is required for offboarding.")
                    user_inventory = None
                    if offboarding_inventory is not None and item.target.object_id:
                        user_inventory = offboarding_inventory.for_user(item.target.object_id)
                    group_scope = (
                        offboarding_inventory.group_execution_scope
                        if offboarding_inventory is not None
                        else None
                    )
                    step_results = execute_offboard_user(
                        item.target,
                        mutation,
                        users,
                        graph_client,
                        options=offboarding_options,
                        inventory=user_inventory,
                        group_scope=group_scope,
                        exchange=exchange,
                    )
                    results.extend(step_results)
                elif running.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
                    if group_copy_scope is None:
                        raise ValueError("Group copy scope is missing for execution.")
                    if graph_client is None:
                        raise ValueError("Graph client is required for group membership copy.")
                    step_results = execute_copy_group_memberships(
                        item.target,
                        group_copy_scope,
                        mutation,
                        users,
                        graph_client,
                        session_tenant_id=session.tenant_id,
                        exchange=exchange,
                    )
                    results.extend(step_results)
                else:
                    raise ValueError(f"Unsupported action: {running.action_id}")

        status = _aggregate_plan_status(results)
        finished = running.with_status(status)
        execution = ActionExecutionResult(
            operation_id=running.operation_id,
            action_id=running.action_id,
            status=status,
            target_results=tuple(results),
            completed_at=self._clock(),
        )
        return finished, execution, tuple(credentials)

    def blocked_execution(
        self,
        plan: ActionPlan,
        *,
        reason: str,
    ) -> tuple[ActionPlan, ActionExecutionResult]:
        """Record a non-repeatable blocked execution without Graph mutations."""

        if plan.execution_started:
            if plan.status is not ActionStatus.EXECUTING:
                raise ValueError("This operation has already finished.")
            running = plan
        else:
            running = plan.with_execution_started()
        results = tuple(
            ActionTargetResult(
                target=item.target,
                outcome=TargetOutcome.BLOCKED,
                verification=VerificationState.NOT_APPLICABLE,
                safe_error=reason,
            )
            for item in running.targets
        )
        status = ActionStatus.FAILED
        finished = running.with_status(status)
        execution = ActionExecutionResult(
            operation_id=running.operation_id,
            action_id=running.action_id,
            status=status,
            target_results=results,
            completed_at=self._clock(),
        )
        return finished, execution

    def uncertain_execution(
        self,
        plan: ActionPlan,
        *,
        reason: str,
    ) -> tuple[ActionPlan, ActionExecutionResult]:
        """Record a non-repeatable uncertain execution without further mutations."""

        if plan.execution_started:
            if plan.status is not ActionStatus.EXECUTING:
                raise ValueError("This operation has already finished.")
            running = plan
        else:
            running = plan.with_execution_started()
        results: list[ActionTargetResult] = []
        for item in running.targets:
            if item.eligibility is TargetEligibility.NO_CHANGE:
                results.append(
                    ActionTargetResult(
                        target=item.target,
                        outcome=TargetOutcome.NO_CHANGE,
                        verification=VerificationState.NOT_APPLICABLE,
                        pre_state=item.current_state,
                        requested_change=item.planned_change,
                    )
                )
                continue
            if item.eligibility is not TargetEligibility.ELIGIBLE:
                results.append(
                    ActionTargetResult(
                        target=item.target,
                        outcome=TargetOutcome.BLOCKED,
                        verification=VerificationState.NOT_APPLICABLE,
                        safe_error=item.block_reason,
                    )
                )
                continue
            results.append(
                ActionTargetResult(
                    target=item.target,
                    outcome=TargetOutcome.UNCERTAIN,
                    verification=VerificationState.UNCERTAIN,
                    safe_error=reason,
                )
            )
        finished = running.with_status(ActionStatus.UNCERTAIN)
        execution = ActionExecutionResult(
            operation_id=running.operation_id,
            action_id=running.action_id,
            status=ActionStatus.UNCERTAIN,
            target_results=tuple(results),
            completed_at=self._clock(),
        )
        return finished, execution


def _merge_targets(
    existing: tuple[ActionPlanTarget, ...],
    new_items: tuple[ActionPlanTarget, ...],
) -> tuple[ActionPlanTarget, ...]:
    by_id: dict[str, ActionPlanTarget] = {}
    for item in existing:
        key = _target_key(item.target)
        if key:
            by_id[key] = item
    for item in new_items:
        key = _target_key(item.target)
        if key:
            by_id[key] = item
        elif item.target.input_token:
            by_id[item.target.input_token.casefold()] = item
    return tuple(by_id.values())


def _target_key(target: ActionTarget) -> str | None:
    if target.object_id:
        return target.object_id.casefold()
    return None


def _plan_targets_from_action_targets(
    targets: tuple[ActionTarget, ...],
) -> tuple[ActionPlanTarget, ...]:
    return tuple(
        ActionPlanTarget(
            target=target,
            eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
            live_state="Unresolved",
            current_state="—",
            planned_change="—",
            block_reason=target.resolution_error,
        )
        for target in targets
    )


def _action_target_from_resolution(
    snapshot: TargetIdentity,
    resolution: LiveTargetResolution,
) -> ActionTarget:
    evidence = resolution.evidence or {}
    live_user = evidence.get("user")
    if resolution.status in {
        ResolutionStatus.VERIFIED,
        ResolutionStatus.VERIFIED_CHANGED,
    } and live_user is not None:
        from mono365.graph.models import LiveUser

        if isinstance(live_user, LiveUser):
            return ActionTarget(
                target_type="user",
                object_id=live_user.id,
                display_name=live_user.display_name,
                user_principal_name=live_user.user_principal_name,
                origin=ActionTargetOrigin.SNAPSHOT,
                snapshot_target=snapshot,
                live_user=live_user,
            )
    return ActionTarget(
        target_type="user",
        object_id=None,
        display_name=snapshot.display_name,
        user_principal_name=snapshot.identifier,
        origin=ActionTargetOrigin.SNAPSHOT,
        snapshot_target=snapshot,
        resolution_error=resolution.safe_error or resolution.status.value,
    )


def _preview_targets(
    plan: ActionPlan,
    session: GraphSession,
    missing_capabilities: frozenset[GraphCapability],
) -> tuple[ActionPlanTarget, ...]:
    preview: list[ActionPlanTarget] = []
    operator_id = session.operator.object_id if session.operator else ""
    for item in plan.targets:
        target = item.target
        if plan.action_id in {
            ACTION_DEREGISTER_AUTOPILOT_DEVICES,
            ACTION_DELETE_INTUNE_DEVICES,
            ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
            ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
            ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
        }:
            if missing_capabilities:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_PERMISSION,
                        live_state=_live_state(target),
                        current_state=item.current_state,
                        planned_change=item.planned_change,
                        block_reason="Required action permissions are not available.",
                        warnings=item.warnings,
                    )
                )
                continue
            if not target.is_resolved:
                if item.eligibility is TargetEligibility.NO_CHANGE:
                    preview.append(
                        ActionPlanTarget(
                            target=target,
                            eligibility=TargetEligibility.NO_CHANGE,
                            live_state=item.live_state,
                            current_state=item.current_state,
                            planned_change=item.planned_change,
                            block_reason=item.block_reason,
                            warnings=item.warnings,
                        )
                    )
                    continue
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                        live_state=_live_state(target),
                        current_state=item.current_state,
                        planned_change=item.planned_change,
                        block_reason=target.resolution_error or "Device is unresolved.",
                        warnings=item.warnings,
                    )
                )
                continue
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=item.eligibility,
                    live_state=_live_state(target),
                    current_state=item.current_state,
                    planned_change=item.planned_change,
                    block_reason=item.block_reason,
                    warnings=item.warnings,
                )
            )
            continue
        if missing_capabilities:
            if plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_PERMISSION,
                        live_state=_live_state(target),
                        current_state=item.current_state,
                        planned_change=item.planned_change,
                        block_reason="Required action permissions are not available.",
                        warnings=item.warnings,
                    )
                )
            else:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_PERMISSION,
                        live_state=_live_state(target),
                        current_state="—",
                        planned_change=_planned_change(plan.action_id),
                        block_reason="Required action permissions are not available.",
                    )
                )
            continue
        if not target.is_resolved:
            if plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                        live_state="Unresolved",
                        current_state=item.current_state,
                        planned_change=item.planned_change,
                        block_reason=target.resolution_error or "Target is unresolved.",
                        warnings=item.warnings,
                    )
                )
            else:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                        live_state="Unresolved",
                        current_state="—",
                        planned_change=_planned_change(plan.action_id),
                        block_reason=target.resolution_error or "Target is unresolved.",
                    )
                )
            continue
        if plan.action_id == ACTION_REVOKE_SESSIONS:
            external_reason = revoke_sessions_block_reason(target.live_user)
            if external_reason:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_EXTERNAL,
                        live_state=_live_state(target),
                        current_state="Sessions active",
                        planned_change=_planned_change(plan.action_id),
                        block_reason=external_reason,
                    )
                )
                continue
        if plan.action_id == ACTION_RESET_PASSWORD:
            block_reason = reset_password_block_reason(
                target.live_user,
                operator_object_id=operator_id,
                target_object_id=target.object_id,
            )
            if block_reason:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_EXTERNAL,
                        live_state=_live_state(target),
                        current_state=password_current_state(target.live_user),
                        planned_change=_planned_change(plan.action_id),
                        block_reason=block_reason,
                    )
                )
                continue
        if plan.action_id == ACTION_OFFBOARD_USERS:
            block_reason = offboard_self_block_reason(
                operator_object_id=operator_id,
                target_object_id=target.object_id,
            )
            if block_reason:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_SELF_DISABLE,
                        live_state=_live_state(target),
                        current_state=_account_state(target),
                        planned_change=_planned_change(plan.action_id),
                        block_reason=block_reason,
                    )
                )
                continue
        if plan.action_id == ACTION_DELETE_USERS:
            if item.eligibility not in {
                TargetEligibility.ELIGIBLE,
                TargetEligibility.NO_CHANGE,
            }:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=item.eligibility,
                        live_state=_delete_live_state(target),
                        current_state=delete_user_pre_state(target.live_user),
                        planned_change=_planned_change(plan.action_id),
                        block_reason=item.block_reason,
                        warnings=item.warnings,
                    )
                )
                continue
        if plan.action_id == ACTION_CREATE_TAP:
            block_reason = tap_block_reason(
                target.live_user,
                operator_object_id=operator_id,
                target_object_id=target.object_id,
            )
            if block_reason:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.BLOCKED_EXTERNAL,
                        live_state=_live_state(target),
                        current_state="Authentication credential state not modified yet",
                        planned_change=_planned_change(plan.action_id),
                        block_reason=block_reason,
                    )
                )
                continue
        if (
            plan.action_id == ACTION_DISABLE_USERS
            and target.object_id
            and target.object_id.casefold() == operator_id.casefold()
        ):
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.BLOCKED_SELF_DISABLE,
                    live_state=_live_state(target),
                    current_state=_account_state(target),
                    planned_change="Disabled",
                    block_reason=(
                        "Mono365 will not disable the currently signed-in operator account."
                    ),
                )
            )
            continue
        if plan.action_id == ACTION_DISABLE_USERS and target.live_user:
            if target.live_user.account_enabled is False:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.NO_CHANGE,
                        live_state=_live_state(target),
                        current_state="Disabled",
                        planned_change="Already disabled",
                    )
                )
                continue
        warnings: tuple[str, ...] = ()
        if (
            plan.action_id == ACTION_REVOKE_SESSIONS
            and target.object_id
            and target.object_id.casefold() == operator_id.casefold()
        ):
            warnings = (
                "This target is the signed-in operator; the current Mono365 session "
                "may be affected.",
            )
        if plan.action_id == ACTION_RESET_PASSWORD:
            warning_parts = [
                "A new temporary password will replace the current password. The "
                "user will be required to change it at next sign-in.",
            ]
            if target.live_user and target.live_user.on_premises_sync_enabled is True:
                warning_parts.append(SYNCED_PASSWORD_WRITEBACK_WARNING)
            warnings = tuple(warning_parts)
        if plan.action_id == ACTION_CREATE_TAP:
            warnings = (
                "Creating a new Temporary Access Pass can replace an existing "
                "usable TAP for this user.",
            )
        if plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state=_live_state(target),
                    current_state=item.current_state,
                    planned_change=item.planned_change,
                )
            )
            continue
        if plan.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state=_live_state(target),
                    current_state=item.current_state,
                    planned_change=item.planned_change,
                )
            )
            continue
        if plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=item.eligibility,
                    live_state=_live_state(target),
                    current_state=item.current_state,
                    planned_change=item.planned_change,
                    block_reason=item.block_reason,
                    warnings=item.warnings,
                )
            )
            continue
        if plan.action_id == ACTION_OFFBOARD_USERS and is_external_user(target.live_user):
            warnings = (
                "Session revocation is not supported for external users and will be skipped.",
            )
        current_state = "Sessions active"
        live_state = _live_state(target)
        if plan.action_id == ACTION_DISABLE_USERS:
            current_state = _account_state(target)
        elif plan.action_id == ACTION_DELETE_USERS:
            current_state = delete_user_pre_state(target.live_user)
            live_state = _delete_live_state(target)
        elif plan.action_id == ACTION_OFFBOARD_USERS:
            current_state = _account_state(target)
        elif plan.action_id == ACTION_RESET_PASSWORD:
            current_state = password_current_state(target.live_user)
        elif plan.action_id == ACTION_CREATE_TAP:
            current_state = "Authentication credential state not modified yet"
        preview.append(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state=live_state,
                current_state=current_state,
                planned_change=_planned_change(plan.action_id),
                warnings=warnings,
            )
        )
    return tuple(preview)


def _live_state(target: ActionTarget) -> str:
    if target.is_resolved:
        return "Resolved"
    return "Unresolved"


def _account_state(target: ActionTarget) -> str:
    if target.live_user and target.live_user.account_enabled is False:
        return "Disabled"
    if target.live_user and target.live_user.account_enabled is True:
        return "Enabled"
    return "Unknown"


def _refresh_disable_state(plan: ActionPlan, users: GraphUsers) -> ActionPlan:
    from mono365.graph.errors import (
        GraphNetworkError,
        GraphNotFoundError,
        GraphPermissionError,
        GraphRequestError,
    )

    refreshed: list[ActionPlanTarget] = []
    for item in plan.targets:
        target = item.target
        if not target.object_id:
            refreshed.append(item)
            continue
        try:
            live = users.get(target.object_id)
        except GraphNotFoundError:
            reason = "User was not found in the tenant."
            refreshed.append(_blocked_refresh_target(item, reason))
            continue
        except GraphPermissionError:
            reason = (
                "Could not read current account state: delegated permission or "
                "operator role may be insufficient."
            )
            refreshed.append(_blocked_refresh_target(item, reason))
            continue
        except GraphNetworkError:
            reason = "Could not read current account state: Microsoft Graph is unreachable."
            refreshed.append(_blocked_refresh_target(item, reason))
            continue
        except GraphRequestError as error:
            refreshed.append(_blocked_refresh_target(item, error.details.message))
            continue
        except Exception:
            refreshed.append(
                _blocked_refresh_target(
                    item,
                    "Could not read current account state from Microsoft Graph.",
                )
            )
            continue
        updated = ActionTarget(
            target_type=target.target_type,
            object_id=live.id,
            display_name=live.display_name,
            user_principal_name=live.user_principal_name,
            origin=target.origin,
            snapshot_target=target.snapshot_target,
            live_user=live,
            input_token=target.input_token,
        )
        refreshed.append(
            ActionPlanTarget(
                target=updated,
                eligibility=item.eligibility,
                live_state=item.live_state,
                current_state=item.current_state,
                planned_change=item.planned_change,
                block_reason=item.block_reason,
                warnings=item.warnings,
            )
        )
    return plan.with_targets(tuple(refreshed))


def _blocked_refresh_target(item: ActionPlanTarget, reason: str) -> ActionPlanTarget:
    target = item.target
    blocked = ActionTarget(
        target_type=target.target_type,
        object_id=target.object_id,
        display_name=target.display_name,
        user_principal_name=target.user_principal_name,
        origin=target.origin,
        snapshot_target=target.snapshot_target,
        live_user=None,
        input_token=target.input_token,
        resolution_error=reason,
    )
    return ActionPlanTarget(
        target=blocked,
        eligibility=item.eligibility,
        live_state="Unresolved",
        current_state="—",
        planned_change=item.planned_change,
        block_reason=reason,
        warnings=item.warnings,
    )


def _delete_live_state(target: ActionTarget) -> str:
    if not target.is_resolved:
        return "Unresolved"
    return f"Resolved · {user_type_label(target.live_user)}"


def _delete_block_eligibility(block_reason: str) -> TargetEligibility:
    lowered = block_reason.casefold()
    if "signed-in operator" in lowered:
        return TargetEligibility.BLOCKED_SELF_DISABLE
    if "synchronized" in lowered:
        return TargetEligibility.BLOCKED_EXTERNAL
    return TargetEligibility.BLOCKED_AUTH


def _refresh_delete_user_state(
    plan: ActionPlan,
    users: GraphUsers,
    *,
    graph_client: GraphClient | None,
    granted_capabilities: frozenset[GraphCapability],
    operator_object_id: str,
) -> ActionPlan:
    from mono365.graph.errors import (
        GraphNetworkError,
        GraphNotFoundError,
        GraphPermissionError,
        GraphRequestError,
    )

    refreshed: list[ActionPlanTarget] = []
    for item in plan.targets:
        target = item.target
        if not target.object_id:
            refreshed.append(item)
            continue
        try:
            live = users.get(target.object_id)
        except GraphNotFoundError:
            refreshed.append(
                _blocked_delete_refresh_target(
                    item,
                    "User was not found in the tenant.",
                    TargetEligibility.BLOCKED_UNRESOLVED,
                )
            )
            continue
        except GraphPermissionError:
            refreshed.append(
                _blocked_delete_refresh_target(
                    item,
                    (
                        "Could not read current account state: delegated permission or "
                        "operator role may be insufficient."
                    ),
                    TargetEligibility.BLOCKED_PERMISSION,
                )
            )
            continue
        except GraphNetworkError:
            refreshed.append(
                _blocked_delete_refresh_target(
                    item,
                    "Could not read current account state: Microsoft Graph is unreachable.",
                    TargetEligibility.BLOCKED_UNRESOLVED,
                )
            )
            continue
        except GraphRequestError as error:
            refreshed.append(
                _blocked_delete_refresh_target(
                    item,
                    error.details.message,
                    TargetEligibility.BLOCKED_UNRESOLVED,
                )
            )
            continue
        except Exception:
            refreshed.append(
                _blocked_delete_refresh_target(
                    item,
                    "Could not read current account state from Microsoft Graph.",
                    TargetEligibility.BLOCKED_UNRESOLVED,
                )
            )
            continue
        if live.id.casefold() != target.object_id.casefold():
            refreshed.append(
                _blocked_delete_refresh_target(
                    item,
                    (
                        "Live object ID no longer matches the verified target. "
                        "Remove and re-add this user."
                    ),
                    TargetEligibility.BLOCKED_CONFLICT,
                )
            )
            continue
        updated = ActionTarget(
            target_type=target.target_type,
            object_id=live.id,
            display_name=live.display_name,
            user_principal_name=live.user_principal_name,
            origin=target.origin,
            snapshot_target=target.snapshot_target,
            live_user=live,
            input_token=target.input_token,
        )
        block_reason = delete_user_block_reason(
            live,
            operator_object_id=operator_object_id,
            target_object_id=live.id,
            client=graph_client,
            granted_capabilities=granted_capabilities,
        )
        if block_reason:
            blocked_item = ActionPlanTarget(
                target=updated,
                eligibility=item.eligibility,
                live_state=item.live_state,
                current_state=item.current_state,
                planned_change=item.planned_change,
                block_reason=item.block_reason,
                warnings=item.warnings,
            )
            refreshed.append(
                _blocked_delete_refresh_target(
                    blocked_item,
                    block_reason,
                    _delete_block_eligibility(block_reason),
                )
            )
            continue
        refreshed.append(
            ActionPlanTarget(
                target=updated,
                eligibility=item.eligibility,
                live_state=item.live_state,
                current_state=item.current_state,
                planned_change=item.planned_change,
                block_reason=item.block_reason,
                warnings=item.warnings,
            )
        )
    return plan.with_targets(tuple(refreshed))


def _blocked_delete_refresh_target(
    item: ActionPlanTarget,
    reason: str,
    eligibility: TargetEligibility,
) -> ActionPlanTarget:
    target = item.target
    blocked = ActionTarget(
        target_type=target.target_type,
        object_id=target.object_id,
        display_name=target.display_name,
        user_principal_name=target.user_principal_name,
        origin=target.origin,
        snapshot_target=target.snapshot_target,
        live_user=target.live_user,
        input_token=target.input_token,
    )
    return ActionPlanTarget(
        target=blocked,
        eligibility=eligibility,
        live_state=_delete_live_state(blocked),
        current_state=delete_user_pre_state(target.live_user),
        planned_change=item.planned_change,
        block_reason=reason,
        warnings=item.warnings,
    )


def _refreshed_delete_target(
    target: ActionTarget,
    users: GraphUsers,
) -> ActionTarget | ActionTargetResult:
    from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphRequestError

    assert target.object_id is not None
    try:
        live = users.get(target.object_id)
    except GraphNotFoundError:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error="User is no longer present in the active directory.",
            requested_change="Delete user (recoverable)",
        )
    except GraphNetworkError as error:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            safe_error=error.details.message,
            requested_change="Delete user (recoverable)",
        )
    except GraphRequestError as error:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=error.details.message,
            request_id=error.details.request_id,
            requested_change="Delete user (recoverable)",
        )
    if live.id.casefold() != target.object_id.casefold():
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=(
                "Live object ID no longer matches the verified target. "
                "No deletion was attempted."
            ),
            requested_change="Delete user (recoverable)",
        )
    return ActionTarget(
        target_type=target.target_type,
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        origin=target.origin,
        snapshot_target=target.snapshot_target,
        live_user=live,
        input_token=target.input_token,
    )


def _aggregate_plan_status(results: tuple[ActionTargetResult, ...]) -> ActionStatus:
    if not results:
        return ActionStatus.FAILED

    def bucket(result: ActionTargetResult) -> str:
        if result.outcome is TargetOutcome.SKIPPED:
            return "success"
        if result.outcome is TargetOutcome.NO_CHANGE:
            return "success"
        if result.outcome is TargetOutcome.BLOCKED:
            return "failure"
        if result.outcome is TargetOutcome.FAILED:
            return "failure"
        if result.outcome is TargetOutcome.UNCERTAIN:
            return "uncertain"
        if result.verification is VerificationState.VERIFICATION_FAILED:
            return "failure"
        if result.verification is VerificationState.UNCERTAIN:
            return "uncertain"
        if result.outcome is TargetOutcome.SUCCEEDED and result.verification in {
            VerificationState.VERIFIED_SUCCESS,
            VerificationState.ACKNOWLEDGED_DELAYED,
        }:
            return "success"
        if result.outcome is TargetOutcome.SUCCEEDED:
            return "uncertain"
        return "failure"

    buckets = {bucket(result) for result in results}
    if buckets == {"success"}:
        return ActionStatus.SUCCEEDED
    if buckets <= {"uncertain"}:
        return ActionStatus.UNCERTAIN
    if "success" in buckets or "uncertain" in buckets:
        return ActionStatus.PARTIAL
    return ActionStatus.FAILED


def _planned_change(action_id: str) -> str:
    if action_id == ACTION_REVOKE_SESSIONS:
        return "Revoke sign-in sessions"
    if action_id == ACTION_DISABLE_USERS:
        return "Disabled"
    if action_id == ACTION_DELETE_USERS:
        return "Delete user (recoverable)"
    if action_id == ACTION_RESET_PASSWORD:
        return "Reset password"
    if action_id == ACTION_CREATE_TAP:
        return "Create Temporary Access Pass"
    if action_id == ACTION_OFFBOARD_USERS:
        return "Offboard user"
    if action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
        return "Copy group memberships"
    return "—"
