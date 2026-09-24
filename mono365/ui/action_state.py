"""Qt controller for action planning and execution."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.audit import ActionAuditStore
from mono365.actions.definitions import build_default_registry
from mono365.actions.engine import ActionEngine
from mono365.actions.plan import ActionPlan, ActionPreflight
from mono365.actions.resolution import parse_identifier_lines
from mono365.graph.errors import GraphNotConnectedError
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity, TargetType


class _ActionSignals(QObject):
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)


class _ActionWorker(QRunnable):
    def __init__(self, operation: Callable[[], object]) -> None:
        super().__init__()
        self.signals = _ActionSignals()
        self._operation = operation

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:  # pragma: no cover - boundary
            self.signals.failed.emit(str(error))
        else:
            self.signals.completed.emit(value)


class ActionFlowController(QObject):
    plan_changed = pyqtSignal(object)
    preflight_changed = pyqtSignal(object)
    execution_completed = pyqtSignal(object)
    execution_failed = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)

    def __init__(
        self,
        graph_service: GraphSessionService,
        audit_store: ActionAuditStore,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._audit = audit_store
        self._engine = ActionEngine(build_default_registry())
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._plan: ActionPlan | None = None
        self._preflight: ActionPreflight | None = None
        self._busy = False
        self._workers: set[_ActionWorker] = set()

    @property
    def plan(self) -> ActionPlan | None:
        return self._plan

    @property
    def preflight(self) -> ActionPreflight | None:
        return self._preflight

    @property
    def busy(self) -> bool:
        return self._busy

    def start_action(self, action_id: str) -> None:
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before starting an action.")
        self._plan = self._engine.create_plan(action_id, session)
        self._preflight = None
        self.plan_changed.emit(self._plan)

    def add_manual_input(self, text: str) -> None:
        plan = self._require_plan()
        session = self._require_session()
        users = self._graph.graph_users()
        identifiers = parse_identifier_lines(text)
        self._plan = self._engine.add_manual_targets(plan, identifiers, users)
        self._run_preflight(session)

    def add_basket_targets(self, targets: tuple[TargetIdentity, ...]) -> None:
        plan = self._require_plan()
        session = self._require_session()
        resolver = self._graph.resolver
        if resolver is None:
            raise ValueError("Live resolver is not available.")
        user_targets = tuple(
            item for item in targets if item.target_type is TargetType.USER
        )
        self._plan = self._engine.add_snapshot_targets(plan, user_targets, resolver)
        self._run_preflight(session)

    def refresh_preflight(self) -> None:
        session = self._require_session()
        self._run_preflight(session)

    def confirm_plan(self) -> None:
        if self._plan is None:
            return
        self._plan = self._engine.mark_confirmed(self._plan)
        self.plan_changed.emit(self._plan)

    def execute(self) -> None:
        plan = self._require_plan()
        if not plan.execute_allowed:
            raise ValueError("Plan is not ready to execute.")
        session = self._require_session()
        self._set_busy(True)

        def operation() -> ActionPlan:
            mutation = self._graph.mutation_client()
            users = self._graph.graph_users()
            finished, execution = self._engine.execute(
                plan,
                session,
                mutation,
                users,
            )
            self._audit.append_execution(finished, execution)
            return finished

        worker = _ActionWorker(operation)
        self._workers.add(worker)
        worker.signals.completed.connect(self._execution_done, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(self._execution_error, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)

    def clear_plan(self) -> None:
        self._plan = None
        self._preflight = None
        self.plan_changed.emit(None)

    def _run_preflight(self, session: GraphSession) -> None:
        if self._plan is None:
            return
        users = self._graph.graph_users()
        plan, preflight = self._engine.run_preflight(
            self._plan,
            session,
            users=users,
        )
        self._plan = plan
        self._preflight = preflight
        self.plan_changed.emit(plan)
        self.preflight_changed.emit(preflight)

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

    @pyqtSlot(object)
    def _execution_done(self, plan: ActionPlan) -> None:
        self._workers.discard(self.sender())  # type: ignore[arg-type]
        self._plan = plan
        self._set_busy(False)
        self.plan_changed.emit(plan)
        self.execution_completed.emit(plan)

    @pyqtSlot(str)
    def _execution_error(self, message: str) -> None:
        self._set_busy(False)
        self.execution_failed.emit(message)
