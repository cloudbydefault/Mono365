"""Qt controller for action planning and execution."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.audit import ActionAuditStore
from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    build_default_registry,
)
from mono365.actions.group_copy_preview import format_group_copy_preview_summary
from mono365.actions.access_package_management import (
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
)
from mono365.actions.access_package_management_prepare import (
    build_access_package_management_scope,
)
from mono365.actions.access_package_management_preview import (
    format_access_package_management_preview_summary,
)
from mono365.actions.autopilot_cleanup import AutopilotCleanupCandidate
from mono365.actions.autopilot_deregistration import AutopilotDeregistrationScope
from mono365.actions.autopilot_deregistration_prepare import (
    build_autopilot_deregistration_scope,
)
from mono365.actions.autopilot_deregistration_preview import (
    format_autopilot_deregistration_preview_summary,
)
from mono365.actions.intune_cleanup import IntuneCleanupCandidate
from mono365.actions.intune_device_delete import IntuneDeviceDeleteScope
from mono365.actions.intune_device_delete_prepare import (
    build_intune_device_delete_scope,
)
from mono365.actions.intune_device_delete_preview import (
    format_intune_device_delete_preview_summary,
)
from mono365.actions.shared_mailbox_delegation import SharedMailboxDelegationScope
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
    resolve_delegates_from_identities,
)
from mono365.actions.shared_mailbox_delegation_preview import (
    format_shared_mailbox_preview_summary,
)
from mono365.actions.distribution_group_delegation import DistributionGroupDelegationScope
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.actions.distribution_group_delegation_preview import (
    format_distribution_list_preview_summary,
)
from mono365.actions.distribution_list_membership import DistributionListMembershipScope
from mono365.actions.distribution_list_membership_prepare import (
    build_distribution_list_membership_scope,
    user_from_exchange_delegate,
)
from mono365.actions.distribution_list_membership_preview import (
    format_distribution_list_membership_preview_summary,
)
from mono365.actions.group_management_preview import format_group_management_preview_summary
from mono365.actions.group_membership_management import (
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
)
from mono365.actions.group_membership_management_prepare import (
    build_group_membership_management_scope,
    scope_requires_exchange as management_scope_requires_exchange,
)
from mono365.actions.group_membership_copy import (
    GroupMembershipCopyDirection,
    GroupMembershipCopyScope,
    build_group_membership_copy_scope,
    scope_requires_exchange,
)
from mono365.tools.group_compare import GroupComparisonResult
from mono365.actions.offboarding_config import (
    OffboardingOptions,
    format_offboarding_preview_summary,
    offboarding_capabilities_for_options,
    validate_offboarding_configuration,
)
from mono365.actions.offboarding_inventory import OffboardingInventory
from mono365.actions.offboarding_refresh import refresh_offboarding_plan_targets
from mono365.graph.offboarding_read import discover_offboarding_inventory
from mono365.actions.ephemeral import EphemeralCredentialStore
from mono365.actions.password_reset_config import (
    PasswordResetExecutionInput,
    PasswordResetMode,
    PasswordResetOptions,
    format_password_reset_preview_summary,
    validate_password_reset_options,
)
from mono365.actions.password_reset_generator import generate_passwords_for_targets
from mono365.actions.tap_config import TapOptions, format_tap_preview_summary, validate_tap_options
from mono365.actions.engine import ActionEngine
from mono365.actions.execution_bundle import ActionExecutionOutcome, BoundActionExecution
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPreflight,
    ActionStatus,
    TargetEligibility,
)
from mono365.graph.errors import GraphNotFoundError
from mono365.actions.assisted_resolution import (
    AssistedResolutionResult,
    build_assisted_action_target,
    rank_assisted_candidates,
)
from mono365.actions.resolution import parse_identifier_lines
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_operations import GraphAuthOperations
from mono365.graph.errors import GraphNotConnectedError
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.exchange.session import ExchangeSessionService
from mono365.actions.offboarding_exchange import (
    enrich_inventory_exchange_verification,
    exchange_cleanup_available,
)
from mono365.targets.models import TargetIdentity, TargetType

logger = logging.getLogger(__name__)

_BUSY_ACTION_MESSAGE = "Finish the current action before starting another one."

_UNEXPECTED_EXECUTION_DETAIL = (
    "The action ended unexpectedly and its final Microsoft 365 state is unknown. "
    "Verify the target before retrying."
)
_UNEXPECTED_PREPARATION_ERROR = (
    "Target preparation failed because of an unexpected internal error. "
    "Review the application log and try again."
)


class _ActionSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _ActionWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        generation: int,
        token: int,
    ) -> None:
        super().__init__()
        self.signals = _ActionSignals()
        self._operation = operation
        self.kind = kind
        self.generation = generation
        self.token = token

    def run(self) -> None:
        try:
            value = self._operation()
        except ValueError as error:
            if self.kind in ("prepare", "assisted_apply", "assisted_search"):
                self.signals.failed.emit(self, str(error))
            else:
                logger.exception("Action worker failed (%s)", self.kind)
                message = (
                    _UNEXPECTED_EXECUTION_DETAIL
                    if self.kind == "execute"
                    else _UNEXPECTED_PREPARATION_ERROR
                )
                self.signals.failed.emit(self, message)
        except Exception:
            logger.exception("Action worker failed unexpectedly (%s)", self.kind)
            message = (
                _UNEXPECTED_EXECUTION_DETAIL
                if self.kind == "execute"
                else _UNEXPECTED_PREPARATION_ERROR
            )
            self.signals.failed.emit(self, message)
        else:
            self.signals.completed.emit(self, value)


@dataclass(frozen=True, slots=True)
class PreparationResult:
    plan: ActionPlan
    preflight: ActionPreflight
    group_copy_scope: GroupMembershipCopyScope | None = None
    group_management_scope: GroupMembershipManagementScope | None = None
    access_package_management_scope: AccessPackageManagementScope | None = None
    autopilot_deregistration_scope: AutopilotDeregistrationScope | None = None
    intune_device_delete_scope: IntuneDeviceDeleteScope | None = None
    shared_mailbox_delegation_scope: SharedMailboxDelegationScope | None = None
    distribution_group_delegation_scope: DistributionGroupDelegationScope | None = None
    distribution_list_membership_scope: DistributionListMembershipScope | None = None


@dataclass(frozen=True, slots=True)
class AssistedSearchPayload:
    input_token: str
    search_text: str
    result: AssistedResolutionResult
    graph_generation: int
    tenant_id: str
    search_token: int


@dataclass(frozen=True, slots=True)
class _OffboardingDiscoveryResult:
    inventory: OffboardingInventory
    plan: ActionPlan


class ActionFlowController(QObject):
    plan_changed = pyqtSignal(object)
    preflight_changed = pyqtSignal(object)
    preparation_started = pyqtSignal()
    preparation_failed = pyqtSignal(str)
    execution_completed = pyqtSignal(object)
    execution_failed = pyqtSignal(str)
    audit_warning = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    offboarding_discovery_completed = pyqtSignal(object)
    assisted_search_completed = pyqtSignal(object)
    assisted_search_failed = pyqtSignal(str)
    assisted_resolution_applied = pyqtSignal(object)

    def __init__(
        self,
        graph_service: GraphSessionService,
        audit_store: ActionAuditStore,
        *,
        exchange_service: ExchangeSessionService | None = None,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._exchange = exchange_service or ExchangeSessionService()
        self._audit = audit_store
        self._engine = ActionEngine(build_default_registry())
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._plan: ActionPlan | None = None
        self._preflight: ActionPreflight | None = None
        self._last_execution: ActionExecutionResult | None = None
        self._busy = False
        self._preparation_token = 0
        self._workers: set[_ActionWorker] = set()
        self._ephemeral = EphemeralCredentialStore()
        self._password_reset_input: PasswordResetExecutionInput | None = None
        self._tap_options: TapOptions | None = None
        self._offboarding_options: OffboardingOptions | None = None
        self._offboarding_inventory: OffboardingInventory | None = None
        self._offboarding_discovery_token = 0
        self._assisted_search_token = 0
        self._group_copy_scope: GroupMembershipCopyScope | None = None
        self._group_management_scope: GroupMembershipManagementScope | None = None
        self._access_package_management_scope: AccessPackageManagementScope | None = None
        self._autopilot_deregistration_scope: AutopilotDeregistrationScope | None = None
        self._intune_device_delete_scope: IntuneDeviceDeleteScope | None = None
        self._shared_mailbox_delegation_scope: SharedMailboxDelegationScope | None = None
        self._distribution_group_delegation_scope: DistributionGroupDelegationScope | None = None
        self._distribution_list_membership_scope: DistributionListMembershipScope | None = None

    @property
    def plan(self) -> ActionPlan | None:
        return self._plan

    @property
    def preflight(self) -> ActionPreflight | None:
        return self._preflight

    @property
    def last_execution(self) -> ActionExecutionResult | None:
        return self._last_execution

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def ephemeral_credentials(self):
        return self._ephemeral.credentials

    def clear_ephemeral_credentials(self) -> None:
        self._ephemeral.clear()

    @property
    def password_reset_configured(self) -> bool:
        return self._password_reset_input is not None

    @property
    def password_reset_preview_summary(self) -> str | None:
        if self._password_reset_input is None:
            return None
        return format_password_reset_preview_summary(self._password_reset_input.options)

    def configure_password_reset(
        self,
        options: PasswordResetOptions,
        *,
        manual_password: str = "",
    ) -> None:
        if self._password_reset_input is not None:
            self._password_reset_input.clear_secrets()
        self._password_reset_input = PasswordResetExecutionInput(
            options=options,
            manual_password=manual_password,
        )

    def clear_password_reset_configuration(self) -> None:
        if self._password_reset_input is not None:
            self._password_reset_input.clear_secrets()
        self._password_reset_input = None

    @property
    def tap_configured(self) -> bool:
        return self._tap_options is not None

    @property
    def tap_preview_summary(self) -> str | None:
        if self._tap_options is None:
            return None
        return format_tap_preview_summary(self._tap_options)

    def configure_tap(self, options: TapOptions) -> None:
        validate_tap_options(options)
        self._tap_options = options

    def clear_tap_configuration(self) -> None:
        self._tap_options = None

    @property
    def offboarding_configured(self) -> bool:
        return self._offboarding_options is not None

    @property
    def offboarding_options(self) -> OffboardingOptions | None:
        return self._offboarding_options

    @property
    def offboarding_inventory(self) -> OffboardingInventory | None:
        return self._offboarding_inventory

    @property
    def offboarding_preview_summary(self) -> str | None:
        if self._offboarding_options is None or self._offboarding_inventory is None:
            return None
        session = self._require_session()
        return format_offboarding_preview_summary(
            self._offboarding_options,
            self._offboarding_inventory,
            granted=session.granted_capabilities,
        )

    def configure_offboarding(
        self,
        options: OffboardingOptions,
        inventory: OffboardingInventory,
        granted: frozenset | None = None,
    ) -> None:
        from mono365.actions.offboarding_group_scope import attach_group_execution_scope

        session = self._require_session()
        granted_caps = granted or session.granted_capabilities
        exchange_available = exchange_cleanup_available(
            self._exchange, session.tenant_id
        )
        inventory = attach_group_execution_scope(
            inventory,
            options,
            granted_caps,
            exchange_cleanup_available=exchange_available,
            frozen_tenant_id=session.tenant_id,
        )
        validate_offboarding_configuration(options, inventory)
        self._offboarding_options = options
        self._offboarding_inventory = inventory
        if self._plan is not None:
            caps = offboarding_capabilities_for_options(
                options, inventory, granted_caps
            )
            self._plan = self._plan.with_required_capabilities(caps)
            self._run_preflight(session)

    def clear_offboarding_configuration(self) -> None:
        self._offboarding_discovery_token += 1
        self._offboarding_options = None
        self._offboarding_inventory = None

    @property
    def group_copy_scope(self) -> GroupMembershipCopyScope | None:
        return self._group_copy_scope

    @property
    def group_copy_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_COPY_GROUP_MEMBERSHIPS:
            return True
        if self._group_copy_scope is None:
            return False
        if scope_requires_exchange(self._group_copy_scope):
            session = self._graph.session
            if session is None:
                return False
            return exchange_cleanup_available(self._exchange, session.tenant_id)
        return True

    @property
    def group_copy_preview_summary(self) -> str | None:
        if self._group_copy_scope is None:
            return None
        return format_group_copy_preview_summary(self._group_copy_scope)

    def clear_group_copy_configuration(self) -> None:
        self._group_copy_scope = None

    @property
    def group_management_scope(self) -> GroupMembershipManagementScope | None:
        return self._group_management_scope

    @property
    def group_management_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_MANAGE_GROUP_MEMBERSHIPS:
            return True
        if self._group_management_scope is None:
            return False
        if management_scope_requires_exchange(self._group_management_scope):
            session = self._graph.session
            if session is None:
                return False
            return exchange_cleanup_available(self._exchange, session.tenant_id)
        return True

    @property
    def group_management_preview_summary(self) -> str | None:
        if self._group_management_scope is None:
            return None
        return format_group_management_preview_summary(self._group_management_scope)

    def clear_group_management_configuration(self) -> None:
        self._group_management_scope = None

    @property
    def access_package_management_scope(self) -> AccessPackageManagementScope | None:
        return self._access_package_management_scope

    @property
    def access_package_management_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_MANAGE_ACCESS_PACKAGES:
            return True
        return self._access_package_management_scope is not None

    @property
    def access_package_management_preview_summary(self) -> str | None:
        if self._access_package_management_scope is None:
            return None
        return format_access_package_management_preview_summary(
            self._access_package_management_scope
        )

    def clear_access_package_management_configuration(self) -> None:
        self._access_package_management_scope = None

    @property
    def autopilot_deregistration_scope(self) -> AutopilotDeregistrationScope | None:
        return self._autopilot_deregistration_scope

    @property
    def autopilot_deregistration_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            return True
        return self._autopilot_deregistration_scope is not None

    @property
    def autopilot_deregistration_preview_summary(self) -> str | None:
        if self._autopilot_deregistration_scope is None:
            return None
        return format_autopilot_deregistration_preview_summary(
            self._autopilot_deregistration_scope
        )

    def clear_autopilot_deregistration_configuration(self) -> None:
        self._autopilot_deregistration_scope = None

    @property
    def intune_device_delete_scope(self) -> IntuneDeviceDeleteScope | None:
        return self._intune_device_delete_scope

    @property
    def intune_device_delete_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_DELETE_INTUNE_DEVICES:
            return True
        return self._intune_device_delete_scope is not None

    @property
    def intune_device_delete_preview_summary(self) -> str | None:
        if self._intune_device_delete_scope is None:
            return None
        return format_intune_device_delete_preview_summary(
            self._intune_device_delete_scope
        )

    def clear_intune_device_delete_configuration(self) -> None:
        self._intune_device_delete_scope = None

    @property
    def shared_mailbox_delegation_scope(self) -> SharedMailboxDelegationScope | None:
        return self._shared_mailbox_delegation_scope

    @property
    def shared_mailbox_delegation_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            return True
        return self._shared_mailbox_delegation_scope is not None

    @property
    def shared_mailbox_delegation_preview_summary(self) -> str | None:
        if self._shared_mailbox_delegation_scope is None:
            return None
        return format_shared_mailbox_preview_summary(
            self._shared_mailbox_delegation_scope
        )

    def clear_shared_mailbox_delegation_configuration(self) -> None:
        self._shared_mailbox_delegation_scope = None

    @property
    def distribution_group_delegation_scope(self) -> DistributionGroupDelegationScope | None:
        return self._distribution_group_delegation_scope

    @property
    def distribution_group_delegation_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS:
            return True
        return self._distribution_group_delegation_scope is not None

    @property
    def distribution_list_delegation_preview_summary(self) -> str | None:
        if self._distribution_group_delegation_scope is None:
            return None
        return format_distribution_list_preview_summary(
            self._distribution_group_delegation_scope
        )

    def clear_distribution_group_delegation_configuration(self) -> None:
        self._distribution_group_delegation_scope = None

    @property
    def distribution_list_membership_scope(self) -> DistributionListMembershipScope | None:
        return self._distribution_list_membership_scope

    @property
    def distribution_list_membership_ready(self) -> bool:
        plan = self._plan
        if plan is None or plan.action_id != ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
            return True
        return self._distribution_list_membership_scope is not None

    @property
    def distribution_list_membership_preview_summary(self) -> str | None:
        if self._distribution_list_membership_scope is None:
            return None
        return format_distribution_list_membership_preview_summary(
            self._distribution_list_membership_scope
        )

    def clear_distribution_list_membership_configuration(self) -> None:
        self._distribution_list_membership_scope = None

    def prepare_distribution_list_members(self, request) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        if not session.allows_production_actions:
            raise ValueError(
                "Deployment authentication is required for production actions."
            )

        def operation() -> PreparationResult:
            worker = self._exchange.worker_client()
            users = self._graph.graph_users()
            resolved = resolve_delegates_from_identities(
                worker,
                users,
                request.user_identities,
            )
            if isinstance(resolved, str):
                raise ValueError(resolved)
            members = tuple(user_from_exchange_delegate(person) for person in resolved)
            prepared = build_distribution_list_membership_scope(
                self._exchange,
                tenant_id=session.tenant_id,
                graph_generation=self._graph.generation,
                add_groups=getattr(request, "add_groups", ()) or getattr(request, "groups", ()),
                remove_groups=getattr(request, "remove_groups", ()),
                users=members,
            )
            if prepared.block_message or prepared.scope is None:
                raise ValueError(
                    prepared.block_message
                    or "Distribution list membership review could not be prepared."
                )
            plan = self._engine.create_distribution_list_members_plan(
                session,
                prepared.scope,
            )
            plan, preflight = self._engine.run_preflight(plan, session)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                distribution_list_membership_scope=prepared.scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_distribution_list_permissions(self, request) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        if not session.allows_production_actions:
            raise ValueError(
                "Deployment authentication is required for production actions."
            )

        def operation() -> PreparationResult:
            worker = self._exchange.worker_client()
            users = self._graph.graph_users()
            delegates = resolve_delegates_from_identities(
                worker,
                users,
                request.delegate_identities,
            )
            if isinstance(delegates, str):
                raise ValueError(delegates)
            requested_by_pair: dict[tuple[str, str], tuple] = {}
            changes = (request.send_as, request.send_on_behalf)
            for group in request.groups:
                group_key = group.exchange_identity.casefold()
                for delegate in delegates:
                    del_key = delegate.object_id.casefold()
                    requested_by_pair[(group_key, del_key)] = changes
            prepared = build_distribution_group_delegation_scope(
                self._exchange,
                tenant_id=session.tenant_id,
                graph_generation=self._graph.generation,
                groups=request.groups,
                delegates=delegates,
                requested_by_pair=requested_by_pair,
                add_delegates_as_members=request.add_delegates_as_members,
            )
            if prepared.block_message or prepared.scope is None:
                raise ValueError(
                    prepared.block_message
                    or "Distribution list review could not be prepared."
                )
            plan = self._engine.create_distribution_list_permissions_plan(
                session,
                prepared.scope,
            )
            plan, preflight = self._engine.run_preflight(plan, session)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                distribution_group_delegation_scope=prepared.scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_shared_mailbox_permissions(self, request) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        if not session.allows_production_actions:
            raise ValueError(
                "Deployment authentication is required for production actions."
            )

        def operation() -> PreparationResult:
            worker = self._exchange.worker_client()
            users = self._graph.graph_users()
            delegates = resolve_delegates_from_identities(
                worker,
                users,
                request.delegate_identities,
            )
            if isinstance(delegates, str):
                raise ValueError(delegates)
            requested_by_pair: dict[tuple[str, str], tuple] = {}
            changes = (
                request.full_access,
                request.send_as,
                request.send_on_behalf,
            )
            for mailbox in request.mailboxes:
                mb_key = mailbox.exchange_identity.casefold()
                for delegate in delegates:
                    del_key = delegate.object_id.casefold()
                    requested_by_pair[(mb_key, del_key)] = changes
            prepared = build_shared_mailbox_delegation_scope(
                self._exchange,
                tenant_id=session.tenant_id,
                graph_generation=self._graph.generation,
                mailboxes=request.mailboxes,
                delegates=delegates,
                requested_by_pair=requested_by_pair,
            )
            if prepared.block_message or prepared.scope is None:
                raise ValueError(
                    prepared.block_message or "Shared mailbox review could not be prepared."
                )
            plan = self._engine.create_shared_mailbox_permissions_plan(
                session,
                prepared.scope,
            )
            plan, preflight = self._engine.run_preflight(plan, session)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                shared_mailbox_delegation_scope=prepared.scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_delete_intune_devices(
        self,
        selected: tuple[IntuneCleanupCandidate, ...],
    ) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        if not session.allows_production_actions:
            raise ValueError(
                "Deployment authentication is required for production actions."
            )
        if not selected:
            raise ValueError("Select at least one eligible Intune device.")

        def operation() -> PreparationResult:
            from mono365.graph.devices import GraphDevices

            client = self._graph.graph_client()
            devices_api = GraphDevices(client)
            prepared = build_intune_device_delete_scope(
                tenant_id=session.tenant_id,
                devices_api=devices_api,
                selected=selected,
                graph_generation=self._graph.generation,
                granted_capabilities=session.granted_capabilities,
            )
            plan = self._engine.create_delete_intune_devices_plan(
                session,
                prepared.scope,
                prepared.live_devices,
            )
            plan, preflight = self._engine.run_preflight(plan, session)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                intune_device_delete_scope=prepared.scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_deregister_autopilot_devices(
        self,
        selected: tuple[AutopilotCleanupCandidate, ...],
    ) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        if not session.allows_production_actions:
            raise ValueError(
                "Deployment authentication is required for production actions."
            )
        if not selected:
            raise ValueError("Select at least one Autopilot registration.")

        def operation() -> PreparationResult:
            from mono365.graph.devices import GraphDevices

            client = self._graph.graph_client()
            devices_api = GraphDevices(client)
            prepared = build_autopilot_deregistration_scope(
                tenant_id=session.tenant_id,
                devices_api=devices_api,
                selected=selected,
                graph_generation=self._graph.generation,
            )
            plan = self._engine.create_deregister_autopilot_plan(
                session,
                prepared.scope,
                prepared.live_devices,
            )
            plan, preflight = self._engine.run_preflight(plan, session)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                autopilot_deregistration_scope=prepared.scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_manage_access_packages(
        self,
        targets: tuple,
        assign_keys: tuple[tuple[str, str], ...],
        remove_package_ids: tuple[str, ...],
    ) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        if not session.allows_production_actions:
            raise ValueError(
                "Deployment authentication is required for production actions."
            )
        from mono365.targets.models import TargetIdentity, TargetType

        non_users = [
            item for item in targets if item.target_type is not TargetType.USER
        ]
        if non_users:
            raise ValueError(
                "Manage access packages supports user targets only."
            )
        if not targets:
            raise ValueError("Select at least one user target.")

        def operation() -> PreparationResult:
            users_api = self._graph.graph_users()
            client = self._graph.graph_client()
            resolved: list = []
            for item in targets:
                object_id = None
                if item.user_hints and item.user_hints.object_id:
                    object_id = item.user_hints.object_id
                if object_id is None:
                    object_id = item.stable_identifier
                live = users_api.get(object_id)
                resolved.append(
                    AccessPackageManagementTarget(
                        object_id=live.id,
                        display_name=live.display_name or item.display_label,
                        user_principal_name=live.user_principal_name
                        or item.primary_identifier,
                    )
                )
            scope = build_access_package_management_scope(
                tenant_id=session.tenant_id,
                users=users_api,
                client=client,
                targets=tuple(resolved),
                assign_keys=assign_keys,
                remove_package_ids=remove_package_ids,
            )
            live_users = {
                user.object_id.casefold(): users_api.get(user.object_id)
                for user in scope.targets
            }
            plan = self._engine.create_manage_access_packages_plan(
                session,
                scope,
                live_users,
            )
            plan, preflight = self._engine.run_preflight(plan, session, users=users_api)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                access_package_management_scope=scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_manage_group_memberships(
        self,
        targets: tuple[TargetIdentity, ...],
        add_group_ids: tuple[str, ...],
        remove_group_ids: tuple[str, ...],
    ) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()
        non_users = [
            item for item in targets if item.target_type is not TargetType.USER
        ]
        if non_users:
            raise ValueError(
                "Manage group memberships supports user targets only. "
                "Remove device or other targets from the basket."
            )
        if not targets:
            raise ValueError("Select at least one user target.")

        def operation() -> PreparationResult:
            users_api = self._graph.graph_users()
            client = self._graph.graph_client()
            resolved: list[GroupMembershipManagementTarget] = []
            for item in targets:
                object_id = None
                if item.user_hints and item.user_hints.object_id:
                    object_id = item.user_hints.object_id
                if object_id is None:
                    resolution = self._graph.resolver.resolve(item) if self._graph.resolver else None
                    if resolution is not None and resolution.live_user is not None:
                        object_id = resolution.live_user.id
                if object_id is None:
                    raise ValueError(
                        f"Target “{item.display_label}” could not be resolved to a live user."
                    )
                live = users_api.get(object_id)
                resolved.append(
                    GroupMembershipManagementTarget(
                        object_id=live.id,
                        display_name=live.display_name or item.display_label,
                        user_principal_name=live.user_principal_name or item.primary_identifier,
                    )
                )
            scope = build_group_membership_management_scope(
                tenant_id=session.tenant_id,
                users=users_api,
                client=client,
                targets=tuple(resolved),
                add_group_ids=add_group_ids,
                remove_group_ids=remove_group_ids,
                exchange=self._exchange,
            )
            live_users = {
                user.object_id.casefold(): users_api.get(user.object_id)
                for user in scope.targets
            }
            plan = self._engine.create_manage_group_memberships_plan(
                session,
                scope,
                live_users,
            )
            plan, preflight = self._engine.run_preflight(plan, session, users=users_api)
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                group_management_scope=scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def prepare_group_membership_copy(
        self,
        comparison: GroupComparisonResult,
        direction: GroupMembershipCopyDirection,
        selected_group_ids: frozenset[str],
    ) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._require_session()

        def operation() -> PreparationResult:
            scope = build_group_membership_copy_scope(
                comparison,
                tenant_id=session.tenant_id,
                direction=direction,
                selected_group_ids=selected_group_ids,
            )
            if scope_requires_exchange(scope) and not exchange_cleanup_available(
                self._exchange,
                session.tenant_id,
            ):
                raise ValueError(
                    "Connect Exchange Online in Settings to copy Exchange-managed "
                    "memberships."
                )
            users = self._graph.graph_users()
            target_live = users.get(scope.target_object_id)
            plan = self._engine.create_group_copy_plan(session, scope, target_live)
            plan, preflight = self._engine.run_preflight(
                plan,
                session,
                users=users,
                graph_client=self._optional_graph_client(),
            )
            return PreparationResult(
                plan=plan,
                preflight=preflight,
                group_copy_scope=scope,
            )

        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self._start_preparation(
            operation,
            generation=self._graph.generation,
            worker_kind="prepare",
        )

    def start_offboarding_discovery(self) -> None:
        if self._plan is None or self._plan.action_id != ACTION_OFFBOARD_USERS:
            return
        if self._busy:
            return
        self._offboarding_discovery_token += 1
        token = self._offboarding_discovery_token
        eligible = [
            item
            for item in self._plan.targets
            if item.eligibility is TargetEligibility.ELIGIBLE
        ]
        targets = tuple(item.target for item in eligible)

        exchange = self._exchange

        def operation() -> _OffboardingDiscoveryResult:
            users_api = self._graph.graph_users()
            client = self._graph.graph_client()
            plan = self._plan
            assert plan is not None
            refreshed_plan = refresh_offboarding_plan_targets(plan, users_api)
            eligible_after = [
                item
                for item in refreshed_plan.targets
                if item.eligibility is TargetEligibility.ELIGIBLE
            ]
            discovery_targets = tuple(item.target for item in eligible_after)
            inventory = discover_offboarding_inventory(
                discovery_targets,
                users_api,
                client,
            )
            tenant_id = plan.tenant_id
            inventory = enrich_inventory_exchange_verification(
                inventory,
                exchange,
                graph_tenant_id=tenant_id,
            )
            return _OffboardingDiscoveryResult(
                inventory=inventory,
                plan=refreshed_plan,
            )

        worker = _ActionWorker(
            operation,
            kind="offboarding_discovery",
            generation=self._graph.generation,
            token=token,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._offboarding_discovery_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._offboarding_discovery_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def start_action(self, action_id: str) -> None:
        if self._busy:
            raise ValueError(_BUSY_ACTION_MESSAGE)
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before starting an action.")
        self._preparation_token += 1
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self._plan = self._engine.create_plan(action_id, session)
        self._preflight = None
        self.plan_changed.emit(self._plan)

    def prepare_manual_input(self, text: str) -> None:
        self._start_preparation(
            lambda: self._prepare_manual(text),
            generation=self._graph.generation,
        )

    def prepare_basket_targets(self, targets: tuple[TargetIdentity, ...]) -> None:
        self._start_preparation(
            lambda: self._prepare_basket(targets),
            generation=self._graph.generation,
        )

    def manual_unresolved_targets(self) -> tuple[ActionTarget, ...]:
        plan = self._plan
        if plan is None:
            return ()
        return tuple(
            item.target
            for item in plan.targets
            if item.target.origin is ActionTargetOrigin.MANUAL_LIVE
            and not item.target.is_resolved
            and item.eligibility is TargetEligibility.BLOCKED_UNRESOLVED
        )

    def start_assisted_search(self, input_token: str, search_text: str) -> None:
        session = self._require_session()
        self._assisted_search_token += 1
        token = self._assisted_search_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> AssistedSearchPayload:
            users_api = self._graph.graph_users()
            discovered = users_api.find_assisted_candidates(search_text)
            ranked = rank_assisted_candidates(
                search_text,
                discovered,
                original_input_token=input_token,
            )
            return AssistedSearchPayload(
                input_token=input_token,
                search_text=search_text,
                result=ranked,
                graph_generation=generation,
                tenant_id=tenant_id,
                search_token=token,
            )

        worker = _ActionWorker(
            operation,
            kind="assisted_search",
            generation=generation,
            token=token,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._assisted_search_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._assisted_search_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def apply_assisted_selection(
        self,
        input_token: str,
        object_id: str,
        *,
        search_generation: int,
        search_tenant_id: str,
    ) -> None:
        self._start_preparation(
            lambda: self._apply_assisted_selection(
                input_token,
                object_id,
                search_generation=search_generation,
                search_tenant_id=search_tenant_id,
            ),
            generation=self._graph.generation,
            worker_kind="assisted_apply",
        )

    def _apply_assisted_selection(
        self,
        input_token: str,
        object_id: str,
        *,
        search_generation: int,
        search_tenant_id: str,
    ) -> PreparationResult:
        plan = self._require_plan()
        session = self._require_session()
        if (
            self._graph.generation != search_generation
            or session.tenant_id.casefold() != search_tenant_id.casefold()
        ):
            raise ValueError(
                "Graph session changed before assisted resolution could be applied."
            )
        users = self._graph.graph_users()
        try:
            live = users.get(object_id)
        except GraphNotFoundError:
            raise ValueError(
                "The selected user is no longer available in the connected tenant."
            ) from None
        resolved = build_assisted_action_target(live, input_token)
        plan = self._engine.replace_assisted_target(
            plan,
            input_token=input_token,
            resolved=resolved,
        )
        if plan.action_id == ACTION_OFFBOARD_USERS:
            self.clear_offboarding_configuration()
        plan, preflight = self._engine.run_preflight(
            plan,
            session,
            users=users,
            graph_client=self._optional_graph_client(),
        )
        return PreparationResult(plan=plan, preflight=preflight)

    def refresh_preflight(self) -> None:
        session = self._require_session()
        self._run_preflight(session)

    def confirm_plan(self) -> None:
        if self._plan is None:
            return
        self._plan = self._engine.mark_confirmed(self._plan)
        self.plan_changed.emit(self._plan)

    def execute(self) -> None:
        if self._busy:
            raise ValueError("An action is already in progress.")
        plan = self._require_plan()
        if plan.execution_started or plan.status is ActionStatus.EXECUTING:
            raise ValueError("This operation has already started.")
        if plan.status in {
            ActionStatus.SUCCEEDED,
            ActionStatus.PARTIAL,
            ActionStatus.UNCERTAIN,
            ActionStatus.FAILED,
        }:
            raise ValueError("This operation has already finished.")
        if not plan.execute_allowed:
            raise ValueError("Plan is not ready to execute.")
        if not plan.confirmed:
            raise ValueError("Plan must be confirmed before execution.")
        if plan.action_id == ACTION_RESET_PASSWORD and self._password_reset_input is None:
            raise ValueError("Password reset options are not configured.")
        if plan.action_id == ACTION_CREATE_TAP and self._tap_options is None:
            raise ValueError("Temporary Access Pass options are not configured.")
        if plan.action_id == ACTION_OFFBOARD_USERS and self._offboarding_options is None:
            raise ValueError("Offboarding options are not configured.")
        if plan.action_id == ACTION_OFFBOARD_USERS:
            from mono365.actions.offboarding_config import validate_offboarding_execution

            validate_offboarding_execution(
                self._offboarding_options,
                self._offboarding_inventory,
            )
        if plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS and self._group_copy_scope is None:
            raise ValueError(
                "Group membership copy scope is missing. "
                "Return to Compare User Groups and prepare the copy again."
            )
        if (
            plan.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS
            and self._group_management_scope is None
        ):
            raise ValueError(
                "Manage group memberships scope is missing. "
                "Return to Access and prepare the review again."
            )
        if (
            plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES
            and self._access_package_management_scope is None
        ):
            raise ValueError(
                "Manage access packages scope is missing. "
                "Return to Access and prepare the review again."
            )
        if (
            plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES
            and self._autopilot_deregistration_scope is None
        ):
            raise ValueError(
                "Autopilot deregistration scope is missing. "
                "Return to Autopilot device cleanup and review again."
            )
        if (
            plan.action_id == ACTION_DELETE_INTUNE_DEVICES
            and self._intune_device_delete_scope is None
        ):
            raise ValueError(
                "Intune device delete scope is missing. "
                "Return to Intune device cleanup and review again."
            )
        if (
            plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS
            and self._shared_mailbox_delegation_scope is None
        ):
            raise ValueError(
                "Shared mailbox permission scope is missing. "
                "Return to Exchange and review again."
            )
        if (
            plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS
            and self._distribution_group_delegation_scope is None
        ):
            raise ValueError(
                "Distribution list permission scope is missing. "
                "Return to Exchange and review again."
            )
        if (
            plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS
            and self._distribution_list_membership_scope is None
        ):
            raise ValueError(
                "Distribution list membership scope is missing. "
                "Return to Exchange and review again."
            )
        session = self._require_session()
        if session.tenant_id.casefold() != plan.tenant_id.casefold():
            raise ValueError("Authenticated tenant does not match the action plan.")

        password_reset_by_target: dict[str, str] | None = None
        try:
            if plan.action_id == ACTION_RESET_PASSWORD:
                password_reset_by_target = self._build_password_reset_secrets(plan)
        except ValueError:
            if self._password_reset_input is not None:
                self._password_reset_input.clear_secrets()
            raise

        executing = plan.with_execution_started()
        self._plan = executing
        self.plan_changed.emit(executing)
        self._set_busy(True)

        tap_options = self._tap_options if plan.action_id == ACTION_CREATE_TAP else None
        offboarding_options = (
            self._offboarding_options if plan.action_id == ACTION_OFFBOARD_USERS else None
        )
        offboarding_inventory = (
            self._offboarding_inventory if plan.action_id == ACTION_OFFBOARD_USERS else None
        )
        graph_client = (
            self._graph.graph_client()
            if plan.action_id
            in {
                ACTION_OFFBOARD_USERS,
                ACTION_COPY_GROUP_MEMBERSHIPS,
                ACTION_MANAGE_GROUP_MEMBERSHIPS,
                ACTION_MANAGE_ACCESS_PACKAGES,
                ACTION_DEREGISTER_AUTOPILOT_DEVICES,
                ACTION_DELETE_INTUNE_DEVICES,
            }
            else None
        )
        group_copy_scope = (
            self._group_copy_scope
            if plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS
            else None
        )
        group_management_scope = (
            self._group_management_scope
            if plan.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS
            else None
        )
        access_package_management_scope = (
            self._access_package_management_scope
            if plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES
            else None
        )
        autopilot_deregistration_scope = (
            self._autopilot_deregistration_scope
            if plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES
            else None
        )
        intune_device_delete_scope = (
            self._intune_device_delete_scope
            if plan.action_id == ACTION_DELETE_INTUNE_DEVICES
            else None
        )
        shared_mailbox_delegation_scope = (
            self._shared_mailbox_delegation_scope
            if plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS
            else None
        )
        distribution_group_delegation_scope = (
            self._distribution_group_delegation_scope
            if plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS
            else None
        )
        distribution_list_membership_scope = (
            self._distribution_list_membership_scope
            if plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS
            else None
        )

        bound = BoundActionExecution(
            plan=executing,
            session=session,
            graph_generation=self._graph.generation,
            mutation=self._graph.mutation_client(),
            users=self._graph.graph_users(),
            auth_ops=GraphAuthOperations(self._graph.graph_client()),
            password_reset_by_target=password_reset_by_target,
            tap_options=tap_options,
            offboarding_options=offboarding_options,
            offboarding_inventory=offboarding_inventory,
            graph_client=graph_client,
            exchange=self._exchange,
            group_copy_scope=group_copy_scope,
            group_management_scope=group_management_scope,
            access_package_management_scope=access_package_management_scope,
            autopilot_deregistration_scope=autopilot_deregistration_scope,
            intune_device_delete_scope=intune_device_delete_scope,
            shared_mailbox_delegation_scope=shared_mailbox_delegation_scope,
            distribution_group_delegation_scope=distribution_group_delegation_scope,
            distribution_list_membership_scope=distribution_list_membership_scope,
        )
        worker = _ActionWorker(
            lambda: self._run_execution(bound),
            kind="execute",
            generation=bound.graph_generation,
            token=0,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._execution_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._execution_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def clear_plan(self) -> None:
        if self._plan is not None and self._plan.status is ActionStatus.EXECUTING:
            raise ValueError("An action is currently executing and cannot be cleared.")
        if self._busy:
            self._preparation_token += 1
        self._plan = None
        self._preflight = None
        self._last_execution = None
        self._ephemeral.clear()
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        self.clear_shared_mailbox_delegation_configuration()
        self.clear_distribution_group_delegation_configuration()
        self.clear_distribution_list_membership_configuration()
        if self._busy:
            self._set_busy(False)
        self.plan_changed.emit(None)

    def _build_password_reset_secrets(self, plan: ActionPlan) -> dict[str, str]:
        assert self._password_reset_input is not None
        eligible = [
            item
            for item in plan.targets
            if item.eligibility is TargetEligibility.ELIGIBLE
        ]
        options = self._password_reset_input.options
        manual = (
            self._password_reset_input.manual_password
            if options.mode is PasswordResetMode.MANUAL
            else ""
        )
        validate_password_reset_options(
            options,
            target_count=len(eligible),
            manual_password=manual,
        )
        manual_for_generator = manual if options.mode is PasswordResetMode.MANUAL else None
        passwords = generate_passwords_for_targets(
            options,
            target_count=len(eligible),
            manual_password=manual_for_generator,
        )
        self._password_reset_input.clear_secrets()
        mapping: dict[str, str] = {}
        for item, password in zip(eligible, passwords, strict=True):
            object_id = item.target.object_id
            if object_id is None:
                raise ValueError("Eligible reset target is missing an object ID.")
            mapping[object_id] = password
        return mapping

    def _prepare_manual(self, text: str) -> PreparationResult:
        plan = self._require_plan()
        session = self._require_session()
        users = self._graph.graph_users()
        identifiers = parse_identifier_lines(text)
        plan = self._engine.add_manual_targets(plan, identifiers, users)
        plan, preflight = self._engine.run_preflight(
            plan,
            session,
            users=users,
            graph_client=self._optional_graph_client(),
        )
        return PreparationResult(plan=plan, preflight=preflight)

    def _prepare_basket(self, targets: tuple[TargetIdentity, ...]) -> PreparationResult:
        plan = self._require_plan()
        session = self._require_session()
        resolver = self._graph.resolver
        if resolver is None:
            raise ValueError("Live resolver is not available.")
        user_targets = tuple(
            item for item in targets if item.target_type is TargetType.USER
        )
        plan = self._engine.add_snapshot_targets(plan, user_targets, resolver)
        users = self._graph.graph_users()
        plan, preflight = self._engine.run_preflight(
            plan,
            session,
            users=users,
            graph_client=self._optional_graph_client(),
        )
        return PreparationResult(plan=plan, preflight=preflight)

    def _start_preparation(
        self,
        operation: Callable[[], PreparationResult],
        *,
        generation: int,
        worker_kind: str = "prepare",
    ) -> None:
        if self._busy:
            raise ValueError("An action is already in progress.")
        self._preparation_token += 1
        token = self._preparation_token
        self._set_busy(True)
        self.preparation_started.emit()
        worker = _ActionWorker(
            operation,
            kind=worker_kind,
            generation=generation,
            token=token,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._preparation_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._preparation_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def _run_execution(self, bound: BoundActionExecution) -> ActionExecutionOutcome:
        try:
            if self._graph.generation != bound.graph_generation:
                finished, execution = self._engine.blocked_execution(
                    bound.plan,
                    reason="Graph session changed before execution could start.",
                )
                return self._finalize_execution(finished, execution)

            current = self._graph.session
            if current is None:
                finished, execution = self._engine.blocked_execution(
                    bound.plan,
                    reason="Graph session is no longer connected.",
                )
                return self._finalize_execution(finished, execution)
            if current.tenant_id.casefold() != bound.session.tenant_id.casefold():
                finished, execution = self._engine.blocked_execution(
                    bound.plan,
                    reason="Authenticated tenant no longer matches this action plan.",
                )
                return self._finalize_execution(finished, execution)

            finished, execution, credentials = self._engine.execute(
                bound.plan,
                bound.session,
                bound.mutation,
                bound.users,
                auth_ops=bound.auth_ops,
                password_reset_by_target=bound.password_reset_by_target,
                tap_options=bound.tap_options,
                offboarding_options=bound.offboarding_options,
                offboarding_inventory=bound.offboarding_inventory,
                graph_client=bound.graph_client,
                exchange=bound.exchange,
                group_copy_scope=bound.group_copy_scope,
                group_management_scope=bound.group_management_scope,
                access_package_management_scope=bound.access_package_management_scope,
                autopilot_deregistration_scope=bound.autopilot_deregistration_scope,
                intune_device_delete_scope=bound.intune_device_delete_scope,
                shared_mailbox_delegation_scope=bound.shared_mailbox_delegation_scope,
                distribution_group_delegation_scope=bound.distribution_group_delegation_scope,
                distribution_list_membership_scope=bound.distribution_list_membership_scope,
                graph_generation=bound.graph_generation,
            )
            return self._finalize_execution(finished, execution, credentials)
        finally:
            if bound.password_reset_by_target is not None:
                bound.password_reset_by_target.clear()

    def _finalize_execution(
        self,
        finished: ActionPlan,
        execution: ActionExecutionResult,
        ephemeral_credentials: tuple = (),
    ) -> ActionExecutionOutcome:
        audit_warning = None
        try:
            self._audit.append_execution(finished, execution)
        except OSError:
            logger.exception("Could not append action audit record")
            audit_warning = (
                "The Microsoft 365 action finished, but the local audit log could "
                "not be written. Review application logs; do not retry blindly."
            )
        return ActionExecutionOutcome(
            plan=finished,
            execution=execution,
            audit_warning=audit_warning,
            ephemeral_credentials=ephemeral_credentials,
        )

    @pyqtSlot(object, object)
    def _assisted_search_done(self, worker: _ActionWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._assisted_search_token:
            return
        if not isinstance(value, AssistedSearchPayload):
            return
        if value.graph_generation != self._graph.generation:
            return
        self.assisted_search_completed.emit(value)

    @pyqtSlot(object, str)
    def _assisted_search_error(self, worker: _ActionWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._assisted_search_token:
            return
        if worker.generation != self._graph.generation:
            return
        self.assisted_search_failed.emit(message)

    def _run_preflight(self, session: GraphSession) -> None:
        if self._plan is None:
            return
        users = self._graph.graph_users()
        plan, preflight = self._engine.run_preflight(
            self._plan,
            session,
            users=users,
            graph_client=self._optional_graph_client(),
        )
        self._plan = plan
        self._preflight = preflight
        self.plan_changed.emit(plan)
        self.preflight_changed.emit(preflight)

    def _optional_graph_client(self):
        from mono365.graph.errors import GraphNotConnectedError

        try:
            return self._graph.graph_client()
        except GraphNotConnectedError:
            return None

    def _require_plan(self) -> ActionPlan:
        if self._plan is None:
            raise ValueError("No action plan is active.")
        return self._plan

    def _require_session(self) -> GraphSession:
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before continuing.")
        return session

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.busy_changed.emit(busy)

    @pyqtSlot(object, object)
    def _preparation_done(self, worker: _ActionWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._preparation_token:
            return
        if worker.generation != self._graph.generation:
            self._set_busy(False)
            self.preparation_failed.emit(
                "Graph session changed before preview could be prepared."
            )
            return
        assert isinstance(value, PreparationResult)
        self._plan = value.plan
        self._preflight = value.preflight
        if value.group_copy_scope is not None:
            self._group_copy_scope = value.group_copy_scope
        if value.group_management_scope is not None:
            self._group_management_scope = value.group_management_scope
        if value.access_package_management_scope is not None:
            self._access_package_management_scope = value.access_package_management_scope
        if value.autopilot_deregistration_scope is not None:
            self._autopilot_deregistration_scope = value.autopilot_deregistration_scope
        if value.intune_device_delete_scope is not None:
            self._intune_device_delete_scope = value.intune_device_delete_scope
        if value.shared_mailbox_delegation_scope is not None:
            self._shared_mailbox_delegation_scope = value.shared_mailbox_delegation_scope
        if value.distribution_group_delegation_scope is not None:
            self._distribution_group_delegation_scope = (
                value.distribution_group_delegation_scope
            )
        if value.distribution_list_membership_scope is not None:
            self._distribution_list_membership_scope = (
                value.distribution_list_membership_scope
            )
        self._set_busy(False)
        self.plan_changed.emit(value.plan)
        self.preflight_changed.emit(value.preflight)

    @pyqtSlot(object, object)
    def _offboarding_discovery_done(self, worker: _ActionWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._offboarding_discovery_token:
            return
        if worker.generation != self._graph.generation:
            return
        assert isinstance(value, _OffboardingDiscoveryResult)
        self._plan = value.plan
        self._offboarding_inventory = value.inventory
        self.plan_changed.emit(value.plan)
        self.offboarding_discovery_completed.emit(value.inventory)

    @pyqtSlot(object, str)
    def _offboarding_discovery_error(self, worker: _ActionWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._offboarding_discovery_token:
            return
        self.preparation_failed.emit(message)

    @pyqtSlot(object, str)
    def _preparation_error(self, worker: _ActionWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._preparation_token:
            return
        self._set_busy(False)
        self.preparation_failed.emit(message)

    @pyqtSlot(object, object)
    def _execution_done(self, worker: _ActionWorker, value: object) -> None:
        self._workers.discard(worker)
        assert isinstance(value, ActionExecutionOutcome)
        if value.ephemeral_credentials:
            self._ephemeral.set_credentials(value.ephemeral_credentials)
        tap_copy = False
        if self._tap_options is not None:
            tap_copy = self._tap_options.copy_to_clipboard
        self.clear_password_reset_configuration()
        self.clear_tap_configuration()
        self.clear_offboarding_configuration()
        self.clear_group_copy_configuration()
        self.clear_group_management_configuration()
        self.clear_access_package_management_configuration()
        self.clear_autopilot_deregistration_configuration()
        self.clear_intune_device_delete_configuration()
        outcome = value
        if isinstance(value, ActionExecutionOutcome) and tap_copy:
            outcome = ActionExecutionOutcome(
                plan=value.plan,
                execution=value.execution,
                audit_warning=value.audit_warning,
                ephemeral_credentials=value.ephemeral_credentials,
                tap_copy_to_clipboard=True,
            )
        self._plan = outcome.plan
        self._last_execution = outcome.execution
        self._set_busy(False)
        self.plan_changed.emit(outcome.plan)
        self.execution_completed.emit(outcome)
        if value.audit_warning:
            self.audit_warning.emit(value.audit_warning)

    @pyqtSlot(object, str)
    def _execution_error(self, worker: _ActionWorker, message: str) -> None:
        self._workers.discard(worker)
        if self._plan is not None and self._plan.status is ActionStatus.EXECUTING:
            finished, execution = self._engine.uncertain_execution(
                self._plan,
                reason=_UNEXPECTED_EXECUTION_DETAIL,
            )
            outcome = self._finalize_execution(finished, execution)
            self._plan = outcome.plan
            self._last_execution = outcome.execution
            self._set_busy(False)
            self.plan_changed.emit(outcome.plan)
            self.execution_completed.emit(outcome)
            if outcome.audit_warning:
                self.audit_warning.emit(outcome.audit_warning)
            self.execution_failed.emit(_UNEXPECTED_EXECUTION_DETAIL)
            return
        self._set_busy(False)
        self.execution_failed.emit(message)
