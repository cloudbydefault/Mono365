import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import (
    ACTION_DISABLE_USERS,
    ACTION_REVOKE_SESSIONS,
)
from mono365.actions.models import RiskLevel
from mono365.actions.plan import (
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    TargetEligibility,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.ui.action_state import ActionFlowController, PreparationResult

TENANT = "11111111-1111-4111-8111-111111111111"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 9, 24, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class FakeGraphService:
    def __init__(self) -> None:
        self.generation = 1
        self._session = GraphSession(
            tenant_id=TENANT,
            account_name="Admin",
            username="admin@example.test",
            home_account_id="home",
            granted_capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS}),
            connected_at=NOW,
            operator=OperatorIdentity(
                object_id="op",
                display_name="Admin",
                user_principal_name="admin@example.test",
                mail=None,
            ),
            auth_provider=AuthProvider.DEPLOYMENT,
        )

    @property
    def session(self):
        return self._session

    def mutation_client(self):
        return MagicMock()

    def graph_users(self):
        return MagicMock()


class HoldPool:
    def __init__(self) -> None:
        self.worker = None

    def start(self, worker) -> None:
        self.worker = worker


def test_start_action_rejected_while_preparation_busy(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock(), thread_pool=HoldPool())
    controller.start_action(ACTION_REVOKE_SESSIONS)
    controller._start_preparation(lambda: PreparationResult(controller._plan, ActionPreflight(True, None, frozenset())), generation=1)
    with pytest.raises(ValueError, match="Finish the current action"):
        controller.start_action(ACTION_DISABLE_USERS)


def test_stale_preparation_cannot_overwrite_new_plan(qapp) -> None:
    service = FakeGraphService()
    pool = HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    controller.start_action(ACTION_REVOKE_SESSIONS)
    plan_a = controller.plan
    controller._start_preparation(
        lambda: PreparationResult(plan_a, ActionPreflight(True, None, frozenset())),
        generation=1,
    )
    controller._preparation_token += 1
    controller._plan = controller._engine.create_plan(ACTION_DISABLE_USERS, service.session)
    plan_b = controller.plan
    assert pool.worker is not None
    controller._preparation_done(
        pool.worker,
        PreparationResult(plan_a, ActionPreflight(True, None, frozenset())),
    )
    assert controller.plan is plan_b


def test_start_action_rejected_while_executing(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock(), thread_pool=HoldPool())
    controller._plan = ActionPlan(
        operation_id="op",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke",
        tenant_id=TENANT,
        operator=service.session.operator,
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.EXECUTING,
        required_capabilities=frozenset({GraphCapability.USER_REVOKE_SESSIONS}),
        confirmed=True,
        execution_started=True,
    )
    controller._set_busy(True)
    with pytest.raises(ValueError, match="Finish the current action"):
        controller.start_action(ACTION_DISABLE_USERS)
