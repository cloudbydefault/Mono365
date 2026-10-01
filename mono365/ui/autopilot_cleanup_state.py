"""Async read-only state for Autopilot device cleanup."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.autopilot_cleanup import (
    AutopilotCleanupCandidate,
    build_autopilot_cleanup_candidates,
)
from mono365.graph.devices import (
    GraphDevices,
    IncompleteAutopilotQuery,
    IncompleteManagedQuery,
)
from mono365.graph.errors import (
    GraphAuthError,
    GraphNetworkError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.session import GraphSessionService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AutopilotCleanupPayload:
    candidates: tuple[AutopilotCleanupCandidate, ...]
    tenant_id: str
    graph_generation: int
    inventory_token: int


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _CleanupWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        token: int,
        generation: int,
        tenant_id: str,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.token = token
        self.generation = generation
        self.tenant_id = tenant_id

    def run(self) -> None:
        try:
            value = self._operation()
        except IncompleteAutopilotQuery:
            self.signals.failed.emit(
                self,
                "Autopilot device inventory could not be loaded completely.",
            )
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Autopilot cleanup worker failed")
            self.signals.failed.emit(
                self,
                "Autopilot cleanup read failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


class AutopilotCleanupController(QObject):
    inventory_completed = pyqtSignal(object)
    inventory_failed = pyqtSignal(str)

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
        self._workers: set[_CleanupWorker] = set()

    def load_inventory(self) -> None:
        session = self._require_session()
        self._inventory_token += 1
        token = self._inventory_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> AutopilotCleanupPayload:
            client = self._graph.graph_client()
            devices_api = GraphDevices(client)
            rows = devices_api.list_autopilot_devices()
            managed_complete = True
            managed = ()
            try:
                managed = devices_api.list_managed_devices()
            except IncompleteManagedQuery:
                managed_complete = False
                managed = ()
            except (
                GraphPermissionError,
                GraphNetworkError,
                GraphRequestError,
                GraphAuthError,
            ):
                managed_complete = False
                managed = ()
            candidates = build_autopilot_cleanup_candidates(
                rows,
                managed,
                managed_inventory_complete=managed_complete,
            )
            return AutopilotCleanupPayload(
                candidates=candidates,
                tenant_id=tenant_id,
                graph_generation=generation,
                inventory_token=token,
            )

        worker = _CleanupWorker(
            operation,
            token=token,
            generation=generation,
            tenant_id=tenant_id,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._inventory_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._inventory_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def invalidate_pending(self) -> None:
        self._inventory_token += 1

    @pyqtSlot(object, object)
    def _inventory_done(self, worker: _CleanupWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, AutopilotCleanupPayload):
            return
        if worker.token != self._inventory_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.inventory_completed.emit(value)

    @pyqtSlot(object, str)
    def _inventory_error(self, worker: _CleanupWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._inventory_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.inventory_failed.emit(message)

    def _worker_context_ok(self, worker: _CleanupWorker) -> bool:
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
                "Connect to Microsoft Graph before reviewing Autopilot cleanup."
            )
        return session
