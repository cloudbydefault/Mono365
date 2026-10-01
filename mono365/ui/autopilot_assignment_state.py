"""Async read-only state for Autopilot assignment workflow."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.autopilot_assignment import AutopilotAssignmentScope
from mono365.actions.autopilot_assignment_prepare import build_autopilot_assignment_scope
from mono365.graph.devices import GraphDevices, IncompleteAutopilotQuery
from mono365.graph.models import LiveAutopilotDevice, LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.users import GraphUsers

logger = logging.getLogger(__name__)

LIVE_AUTOPILOT_USER_SEARCH_DEBOUNCE_MS = 300


@dataclass(frozen=True, slots=True)
class AutopilotInventoryPayload:
    devices: tuple[LiveAutopilotDevice, ...]
    tenant_id: str
    graph_generation: int
    inventory_token: int


@dataclass(frozen=True, slots=True)
class AutopilotUserSearchPayload:
    candidates: tuple[LiveUser, ...]
    query: str
    tenant_id: str
    graph_generation: int
    search_token: int


@dataclass(frozen=True, slots=True)
class AutopilotScopePayload:
    scope: AutopilotAssignmentScope
    tenant_id: str
    graph_generation: int
    prepare_token: int


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _AutopilotWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        tenant_id: str,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.kind = kind
        self.token = token
        self.generation = generation
        self.tenant_id = tenant_id

    def run(self) -> None:
        try:
            value = self._operation()
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except IncompleteAutopilotQuery:
            self.signals.failed.emit(
                self,
                "Autopilot device inventory could not be loaded completely.",
            )
        except Exception:
            logger.exception("Autopilot assignment worker failed (%s)", self.kind)
            self.signals.failed.emit(
                self,
                "Autopilot assignment read failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


class AutopilotAssignmentController(QObject):
    inventory_completed = pyqtSignal(object)
    inventory_failed = pyqtSignal(str)
    user_search_completed = pyqtSignal(object)
    user_search_failed = pyqtSignal(str)
    scope_completed = pyqtSignal(object)
    scope_failed = pyqtSignal(str)

    def __init__(
        self,
        graph_service: GraphSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._inventory_token = 0
        self._search_token = 0
        self._prepare_token = 0
        self._workers: set[_AutopilotWorker] = set()

    def load_inventory(self) -> None:
        session = self._require_session()
        self._inventory_token += 1
        token = self._inventory_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> AutopilotInventoryPayload:
            client = self._graph.graph_client()
            devices_api = GraphDevices(client)
            rows = devices_api.list_autopilot_devices()
            return AutopilotInventoryPayload(
                devices=rows,
                tenant_id=tenant_id,
                graph_generation=generation,
                inventory_token=token,
            )

        self._start(
            operation,
            kind="inventory",
            token=token,
            generation=generation,
            tenant_id=tenant_id,
            on_completed=self._inventory_done,
            on_failed=self._inventory_error,
        )

    def search_users(self, query: str) -> None:
        session = self._require_session()
        needle = query.strip()
        if not needle:
            raise ValueError("Enter a search term.")
        self._search_token += 1
        token = self._search_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> AutopilotUserSearchPayload:
            client = self._graph.graph_client()
            users_api = GraphUsers(client)
            candidates = users_api.find_assisted_candidates(needle, limit=25)
            return AutopilotUserSearchPayload(
                candidates=candidates,
                query=needle,
                tenant_id=tenant_id,
                graph_generation=generation,
                search_token=token,
            )

        self._start(
            operation,
            kind="search",
            token=token,
            generation=generation,
            tenant_id=tenant_id,
            on_completed=self._search_done,
            on_failed=self._search_error,
        )

    def prepare_scope(
        self,
        *,
        selected_autopilot_ids: tuple[str, ...],
        selected_user_object_id: str,
        expected_serial_by_autopilot_id: Mapping[str, str],
    ) -> None:
        session = self._require_session()
        self._prepare_token += 1
        token = self._prepare_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> AutopilotScopePayload:
            client = self._graph.graph_client()
            scope = build_autopilot_assignment_scope(
                tenant_id=tenant_id,
                devices_api=GraphDevices(client),
                users_api=GraphUsers(client),
                selected_autopilot_ids=selected_autopilot_ids,
                selected_user_object_id=selected_user_object_id,
                expected_serial_by_autopilot_id=expected_serial_by_autopilot_id,
            )
            return AutopilotScopePayload(
                scope=scope,
                tenant_id=tenant_id,
                graph_generation=generation,
                prepare_token=token,
            )

        self._start(
            operation,
            kind="prepare",
            token=token,
            generation=generation,
            tenant_id=tenant_id,
            on_completed=self._prepare_done,
            on_failed=self._prepare_error,
        )

    def invalidate_pending(self) -> None:
        self._inventory_token += 1
        self._search_token += 1
        self._prepare_token += 1

    def _start(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        tenant_id: str,
        on_completed,
        on_failed,
    ) -> None:
        worker = _AutopilotWorker(
            operation,
            kind=kind,
            token=token,
            generation=generation,
            tenant_id=tenant_id,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            on_completed,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            on_failed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    @pyqtSlot(object, object)
    def _inventory_done(self, worker: _AutopilotWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, AutopilotInventoryPayload):
            return
        if worker.token != self._inventory_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.inventory_completed.emit(value)

    @pyqtSlot(object, str)
    def _inventory_error(self, worker: _AutopilotWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._inventory_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.inventory_failed.emit(message)

    @pyqtSlot(object, object)
    def _search_done(self, worker: _AutopilotWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, AutopilotUserSearchPayload):
            return
        if worker.token != self._search_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.user_search_completed.emit(value)

    @pyqtSlot(object, str)
    def _search_error(self, worker: _AutopilotWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._search_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.user_search_failed.emit(message)

    @pyqtSlot(object, object)
    def _prepare_done(self, worker: _AutopilotWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, AutopilotScopePayload):
            return
        if worker.token != self._prepare_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.scope_completed.emit(value)

    @pyqtSlot(object, str)
    def _prepare_error(self, worker: _AutopilotWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._prepare_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.scope_failed.emit(message)

    def _worker_context_ok(self, worker: _AutopilotWorker) -> bool:
        if worker.generation != self._graph.generation:
            return False
        session = self._graph.session
        if session is None:
            return False
        return session.tenant_id.casefold() == worker.tenant_id.casefold()

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError(
                "Connect to Microsoft Graph before managing Autopilot devices."
            )
        return session
