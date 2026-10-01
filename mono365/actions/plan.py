"""Action plan lifecycle and execution metadata (non-secret only)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import uuid4

from mono365.actions.models import RiskLevel
from mono365.actions.targets import ActionTarget
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import OperatorIdentity


class ActionStatus(str, Enum):
    DRAFT = "draft"
    PREFLIGHT = "preflight"
    PREVIEW_READY = "preview_ready"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    UNCERTAIN = "uncertain"
    FAILED = "failed"
    BLOCKED = "blocked"


class TargetEligibility(str, Enum):
    ELIGIBLE = "eligible"
    NO_CHANGE = "no_change"
    BLOCKED_UNRESOLVED = "blocked_unresolved"
    BLOCKED_PERMISSION = "blocked_permission"
    BLOCKED_SELF_DISABLE = "blocked_self_disable"
    BLOCKED_CONFLICT = "blocked_conflict"
    BLOCKED_AUTH = "blocked_auth"
    BLOCKED_TENANT = "blocked_tenant"
    BLOCKED_EXTERNAL = "blocked_external"


class VerificationState(str, Enum):
    NOT_APPLICABLE = "not_applicable"
    ACKNOWLEDGED_DELAYED = "acknowledged_delayed"
    VERIFIED_SUCCESS = "verified_success"
    VERIFICATION_FAILED = "verification_failed"
    UNCERTAIN = "uncertain"


class TargetOutcome(str, Enum):
    SUCCEEDED = "succeeded"
    NO_CHANGE = "no_change"
    FAILED = "failed"
    UNCERTAIN = "uncertain"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class ActionPlanTarget:
    target: ActionTarget
    eligibility: TargetEligibility
    live_state: str
    current_state: str
    planned_change: str
    block_reason: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ActionPreflight:
    ready_for_preview: bool
    blocked_reason: str | None
    missing_capabilities: frozenset[GraphCapability]


@dataclass(frozen=True, slots=True)
class ActionVerificationResult:
    state: VerificationState
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class ActionTargetResult:
    target: ActionTarget
    outcome: TargetOutcome
    verification: VerificationState
    safe_error: str | None = None
    request_id: str | None = None
    pre_state: str | None = None
    requested_change: str | None = None
    step_label: str | None = None


@dataclass(frozen=True, slots=True)
class ActionExecutionResult:
    operation_id: str
    action_id: str
    status: ActionStatus
    target_results: tuple[ActionTargetResult, ...]
    completed_at: datetime


@dataclass(frozen=True, slots=True)
class ActionPlan:
    operation_id: str
    action_id: str
    action_label: str
    tenant_id: str
    operator: OperatorIdentity
    created_at: datetime
    targets: tuple[ActionPlanTarget, ...]
    risk_level: RiskLevel
    status: ActionStatus
    required_capabilities: frozenset[GraphCapability]
    confirmed: bool = False
    execution_started: bool = False

    def with_status(self, status: ActionStatus) -> ActionPlan:
        return ActionPlan(
            operation_id=self.operation_id,
            action_id=self.action_id,
            action_label=self.action_label,
            tenant_id=self.tenant_id,
            operator=self.operator,
            created_at=self.created_at,
            targets=self.targets,
            risk_level=self.risk_level,
            status=status,
            required_capabilities=self.required_capabilities,
            confirmed=self.confirmed,
            execution_started=self.execution_started,
        )

    def with_targets(self, targets: tuple[ActionPlanTarget, ...]) -> ActionPlan:
        return ActionPlan(
            operation_id=self.operation_id,
            action_id=self.action_id,
            action_label=self.action_label,
            tenant_id=self.tenant_id,
            operator=self.operator,
            created_at=self.created_at,
            targets=targets,
            risk_level=self.risk_level,
            status=self.status,
            required_capabilities=self.required_capabilities,
            confirmed=self.confirmed,
            execution_started=self.execution_started,
        )

    def with_confirmed(self) -> ActionPlan:
        return ActionPlan(
            operation_id=self.operation_id,
            action_id=self.action_id,
            action_label=self.action_label,
            tenant_id=self.tenant_id,
            operator=self.operator,
            created_at=self.created_at,
            targets=self.targets,
            risk_level=self.risk_level,
            status=self.status,
            required_capabilities=self.required_capabilities,
            confirmed=True,
            execution_started=self.execution_started,
        )

    def with_execution_started(self) -> ActionPlan:
        return ActionPlan(
            operation_id=self.operation_id,
            action_id=self.action_id,
            action_label=self.action_label,
            tenant_id=self.tenant_id,
            operator=self.operator,
            created_at=self.created_at,
            targets=self.targets,
            risk_level=self.risk_level,
            status=ActionStatus.EXECUTING,
            required_capabilities=self.required_capabilities,
            confirmed=True,
            execution_started=True,
        )

    def with_required_capabilities(
        self,
        capabilities: frozenset[GraphCapability],
    ) -> ActionPlan:
        return ActionPlan(
            operation_id=self.operation_id,
            action_id=self.action_id,
            action_label=self.action_label,
            tenant_id=self.tenant_id,
            operator=self.operator,
            created_at=self.created_at,
            targets=self.targets,
            risk_level=self.risk_level,
            status=self.status,
            required_capabilities=capabilities,
            confirmed=self.confirmed,
            execution_started=self.execution_started,
        )

    @property
    def eligible_target_count(self) -> int:
        return sum(
            1
            for item in self.targets
            if item.eligibility is TargetEligibility.ELIGIBLE
        )

    @property
    def ready_to_confirm(self) -> bool:
        if self.execution_started:
            return False
        if self.status is not ActionStatus.PREVIEW_READY:
            return False
        if not self.targets:
            return False
        if any(
            item.eligibility
            not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
            for item in self.targets
        ):
            return False
        return any(item.eligibility is TargetEligibility.ELIGIBLE for item in self.targets)

    @property
    def execute_allowed(self) -> bool:
        if not self.confirmed:
            return False
        if self.execution_started:
            return False
        if self.status is not ActionStatus.PREVIEW_READY:
            return False
        if not self.targets:
            return False
        if any(
            item.eligibility
            not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
            for item in self.targets
        ):
            return False
        if not any(item.eligibility is TargetEligibility.ELIGIBLE for item in self.targets):
            return False
        return True


def new_operation_id() -> str:
    return str(uuid4())
