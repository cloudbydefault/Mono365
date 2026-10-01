"""Async read-only state for Intune device cleanup."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.intune_cleanup import (
    IntuneCleanupCandidate,
    classify_intune_cleanup,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import (
    GraphDevices,
    IncompleteAutopilotQuery,
    IncompleteManagedQuery,
)
from mono365.graph.session import GraphSessionService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IntuneCleanupPayload:
    candidates: tuple[IntuneCleanupCandidate, ...]
    tenant_id: str
    graph_generation: int
    inventory_token: int
    autopilot_inventory_complete: bool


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
        except IncompleteManagedQuery:
            self.signals.failed.emit(
                self,
                "Intune managed device inventory could not be loaded completely.",
            )
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Intune cleanup worker failed")
            self.signals.failed.emit(
                self,
                "Intune cleanup read failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


class IntuneCleanupController(QObject):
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
        autopilot_read = session.has(GraphCapability.AUTOPILOT_DEVICES_READ)

        def operation() -> IntuneCleanupPayload:
            client = self._graph.graph_client()
            devices_api = GraphDevices(client)
            managed = devices_api.list_managed_devices()
            autopilot_by_managed: dict[str, str] = {}
            autopilot_complete = False
            if autopilot_read:
                try:
                    for row in devices_api.list_autopilot_devices():
                        managed_id = (row.managed_device_id or "").strip()
                        if managed_id:
                            autopilot_by_managed[managed_id.casefold()] = row.id
                    autopilot_complete = True
                except IncompleteAutopilotQuery:
                    autopilot_complete = False
                except Exception:
                    logger.exception("Autopilot correlation for Intune cleanup failed")
                    autopilot_complete = False
            candidates: list[IntuneCleanupCandidate] = []
            for device in managed:
                autopilot_id = autopilot_by_managed.get(device.id.casefold())
                candidates.append(
                    classify_intune_cleanup(
                        device,
                        autopilot_id=autopilot_id,
                        autopilot_inventory_complete=autopilot_complete,
                    )
                )
            return IntuneCleanupPayload(
                candidates=tuple(candidates),
                tenant_id=tenant_id,
                graph_generation=generation,
                inventory_token=token,
                autopilot_inventory_complete=autopilot_complete,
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
        if not isinstance(value, IntuneCleanupPayload):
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
                "Connect to Microsoft Graph before reviewing Intune cleanup."
            )
        return session
