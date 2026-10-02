import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import ACTION_REVOKE_SESSIONS
from mono365.actions.execution_bundle import ActionExecutionOutcome
from mono365.actions.models import RiskLevel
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
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.ui.action_state import ActionFlowController

TENANT = "11111111-1111-4111-8111-111111111111"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 9, 24, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _session() -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS}),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _preview_plan() -> ActionPlan:
    target = ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            id=TARGET,
            display_name="User",
            user_principal_name="user@example.test",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
    )
    return ActionPlan(
        operation_id="op-1",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke user sessions",
        tenant_id=TENANT,
        operator=_session().operator,
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Sessions active",
                planned_change="Revoke sign-in sessions",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS}),
        confirmed=True,
    )


class FakeGraphService:
    def __init__(self) -> None:
        self.generation = 1
        self._session = _session()
        self.mutation = MagicMock()
        self.users = MagicMock()
        self._auth = object()

    @property
    def session(self):
        return self._session

    def mutation_client(self):
        return self.mutation

    def graph_users(self):
        return self.users

    def graph_client(self):
        return MagicMock()


class HoldPool:
    def __init__(self) -> None:
        self.worker = None

    def start(self, worker) -> None:
        self.worker = worker


class RunPool:
    def start(self, worker) -> None:
        worker.run()


class FailingAudit:
    def append_execution(self, *_args, **_kwargs) -> None:
        raise OSError("disk full")


def test_execute_transitions_to_executing_before_worker(qapp) -> None:
    service = FakeGraphService()
    pool = HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    controller._plan = _preview_plan()
    controller._preflight = ActionPreflight(True, None, frozenset())
    controller.execute()
    assert pool.worker is not None
    assert controller.plan.status is ActionStatus.EXECUTING
    assert controller.plan.execution_started
    assert controller.busy is True


def test_second_execute_while_busy_is_rejected(qapp) -> None:
    service = FakeGraphService()
    pool = HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    controller._plan = _preview_plan()
    controller.execute()
    with pytest.raises(ValueError, match="already in progress"):
        controller.execute()


def test_only_one_worker_started(qapp) -> None:
    service = FakeGraphService()
    pool = HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    controller._plan = _preview_plan()
    controller.execute()
    assert pool.worker is not None


def test_audit_failure_preserves_execution_result(qapp) -> None:
    from mono365.actions.execution_bundle import BoundActionExecution

    service = FakeGraphService()
    pool = HoldPool()
    controller = ActionFlowController(service, FailingAudit(), thread_pool=pool)
    controller._plan = _preview_plan()
    finished = _preview_plan().with_execution_started().with_status(ActionStatus.SUCCEEDED)
    execution = ActionExecutionResult(
        operation_id="op-1",
        action_id=ACTION_REVOKE_SESSIONS,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=_preview_plan().targets[0].target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
            ),
        ),
        completed_at=NOW,
    )
    controller._engine.execute = MagicMock(return_value=(finished, execution, ()))
    warnings: list[str] = []
    controller.audit_warning.connect(warnings.append, Qt.ConnectionType.DirectConnection)
    controller.execute()
    assert pool.worker is not None
    bound = BoundActionExecution(
        plan=controller.plan,
        session=service.session,
        graph_generation=service.generation,
        mutation=service.mutation,
        users=service.users,
        auth_ops=MagicMock(),
    )
    outcome = controller._run_execution(bound)
    controller._execution_done(pool.worker, outcome)
    assert controller.last_execution is execution
    assert controller.plan.status is ActionStatus.SUCCEEDED
    assert warnings
    with pytest.raises(ValueError, match="already started"):
        controller.execute()


def test_unexpected_worker_failure_becomes_uncertain(qapp) -> None:
    from mono365.actions.execution_bundle import BoundActionExecution

    service = FakeGraphService()
    pool = HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    controller._plan = _preview_plan()
    controller.execute()
    worker = pool.worker
    assert worker is not None
    controller._execution_error(worker, "unexpected")
    assert controller.plan.status is ActionStatus.UNCERTAIN
    assert controller.last_execution is not None
    assert controller.busy is False
    with pytest.raises(ValueError, match="already"):
        controller.execute()


def _terminal_plan(status: ActionStatus) -> ActionPlan:
    return _preview_plan().with_execution_started().with_status(status)


def test_clear_plan_rejects_executing_status(qapp) -> None:
    controller = ActionFlowController(FakeGraphService(), MagicMock())
    controller._plan = _preview_plan().with_execution_started()
    assert controller.plan.status is ActionStatus.EXECUTING
    assert controller.plan.execution_started is True
    with pytest.raises(ValueError, match="currently executing"):
        controller.clear_plan()
    assert controller.plan is not None


@pytest.mark.parametrize(
    "status",
    [
        ActionStatus.SUCCEEDED,
        ActionStatus.PARTIAL,
        ActionStatus.FAILED,
        ActionStatus.UNCERTAIN,
    ],
)
def test_clear_plan_allows_terminal_execution_started(qapp, status: ActionStatus) -> None:
    controller = ActionFlowController(FakeGraphService(), MagicMock())
    controller._plan = _terminal_plan(status)
    assert controller.plan.execution_started is True
    controller.clear_plan()
    assert controller.plan is None


def test_clear_plan_allows_preview_ready(qapp) -> None:
    controller = ActionFlowController(FakeGraphService(), MagicMock())
    controller._plan = _preview_plan()
    assert controller.plan.execution_started is False
    controller.clear_plan()
    assert controller.plan is None


def test_clear_plan_busy_preparation_still_clears(qapp) -> None:
    controller = ActionFlowController(FakeGraphService(), MagicMock())
    controller._plan = _preview_plan()
    controller._set_busy(True)
    token_before = controller._preparation_token
    controller.clear_plan()
    assert controller.plan is None
    assert controller._preparation_token > token_before
    assert controller.busy is False


def test_clear_plan_terminal_does_not_touch_audit_store(qapp) -> None:
    audit = MagicMock()
    controller = ActionFlowController(FakeGraphService(), audit)
    controller._plan = _terminal_plan(ActionStatus.SUCCEEDED)
    controller.clear_plan()
    audit.append_execution.assert_not_called()
    audit.clear.assert_not_called()


def test_new_plan_after_clear_has_independent_operation_id(qapp) -> None:
    controller = ActionFlowController(FakeGraphService(), MagicMock())
    first = _terminal_plan(ActionStatus.SUCCEEDED)
    controller._plan = first
    controller.clear_plan()
    second = _preview_plan().with_status(ActionStatus.PREVIEW_READY)
    second = ActionPlan(
        operation_id="op-2",
        action_id=second.action_id,
        action_label=second.action_label,
        tenant_id=second.tenant_id,
        operator=second.operator,
        created_at=second.created_at,
        targets=second.targets,
        risk_level=second.risk_level,
        status=second.status,
        required_capabilities=second.required_capabilities,
        confirmed=second.confirmed,
        execution_started=second.execution_started,
    )
    controller._plan = second
    assert controller.plan.operation_id != first.operation_id


def test_generation_change_blocks_graph_calls(qapp) -> None:
    service = FakeGraphService()

    class BumpGenerationPool:
        def start(self, worker) -> None:
            service.generation = 2
            worker.run()

    controller = ActionFlowController(service, MagicMock(), thread_pool=BumpGenerationPool())
    controller._plan = _preview_plan()
    controller.execute()
    qapp.processEvents()
    service.mutation.post.assert_not_called()
    assert controller.last_execution is not None
    assert controller.plan.execution_started
