"""Captured execution context to avoid Graph session races."""

from __future__ import annotations

from dataclasses import dataclass, field

from mono365.actions.ephemeral import EphemeralCredential
from mono365.actions.plan import ActionExecutionResult, ActionPlan
from mono365.actions.group_membership_copy import GroupMembershipCopyScope
from mono365.actions.access_package_management import AccessPackageManagementScope
from mono365.actions.autopilot_deregistration import AutopilotDeregistrationScope
from mono365.actions.intune_device_delete import IntuneDeviceDeleteScope
from mono365.actions.distribution_group_delegation import DistributionGroupDelegationScope
from mono365.actions.distribution_list_membership import DistributionListMembershipScope
from mono365.actions.shared_mailbox_delegation import SharedMailboxDelegationScope
from mono365.actions.group_membership_management import GroupMembershipManagementScope
from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import OffboardingInventory
from mono365.actions.tap_config import TapOptions
from mono365.graph.client import GraphClient
from mono365.graph.models import GraphSession
from mono365.graph.auth_operations import GraphAuthOperations
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers
from mono365.exchange.session import ExchangeSessionService


@dataclass(frozen=True, slots=True)
class BoundActionExecution:
    plan: ActionPlan
    session: GraphSession
    graph_generation: int
    mutation: GraphMutationClient
    users: GraphUsers
    auth_ops: GraphAuthOperations
    password_reset_by_target: dict[str, str] | None = field(default=None, repr=False)
    tap_options: TapOptions | None = None
    offboarding_options: OffboardingOptions | None = None
    offboarding_inventory: OffboardingInventory | None = None
    graph_client: GraphClient | None = None
    exchange: ExchangeSessionService | None = None
    group_copy_scope: GroupMembershipCopyScope | None = None
    group_management_scope: GroupMembershipManagementScope | None = None
    access_package_management_scope: AccessPackageManagementScope | None = None
    autopilot_deregistration_scope: AutopilotDeregistrationScope | None = None
    intune_device_delete_scope: IntuneDeviceDeleteScope | None = None
    shared_mailbox_delegation_scope: SharedMailboxDelegationScope | None = None
    distribution_group_delegation_scope: DistributionGroupDelegationScope | None = None
    distribution_list_membership_scope: DistributionListMembershipScope | None = None

    def __repr__(self) -> str:
        return (
            f"BoundActionExecution(plan={self.plan.operation_id!r}, "
            f"password_reset_by_target=redacted)"
        )


@dataclass(frozen=True, slots=True)
class ActionExecutionOutcome:
    plan: ActionPlan
    execution: ActionExecutionResult
    audit_warning: str | None = None
    ephemeral_credentials: tuple[EphemeralCredential, ...] = ()
    tap_copy_to_clipboard: bool = False
