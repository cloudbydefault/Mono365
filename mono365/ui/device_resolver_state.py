"""Async controller for Resolve Devices / Serials (read-only)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.graph.devices import GraphDevices
from mono365.graph.session import GraphSessionService
from mono365.tools.device_resolver import (
    DeviceResolutionBatch,
    DeviceResolverInputError,
    parse_device_resolver_input,
    resolve_device_batch,
)

logger = logging.getLogger(__name__)


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)
    progress = pyqtSignal(object, int, int)


class _DeviceWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        progress_relay: QObject | None = None,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.kind = kind
        self.token = token
        self.generation = generation
        self._progress_relay = progress_relay

    def run(self) -> None:
        try:
            value = self._operation()
        except DeviceResolverInputError as error:
            self.signals.failed.emit(self, str(error))
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Device resolver worker failed (%s)", self.kind)
            self.signals.failed.emit(
                self,
                "Resolve Devices failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


@dataclass(frozen=True, slots=True)
class DeviceResolveCompletedPayload:
    batch: DeviceResolutionBatch
    resolve_token: int


class _ProgressRelay(QObject):
    tick = pyqtSignal(int, int)


class DeviceResolverController(QObject):
    resolve_completed = pyqtSignal(object)
    resolve_failed = pyqtSignal(str)
    resolve_progress = pyqtSignal(int, int)

    def __init__(
        self,
        graph_service: GraphSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._resolve_token = 0
        self._progress = _ProgressRelay()
        self._progress.tick.connect(self.resolve_progress.emit)
        self._workers: set[_DeviceWorker] = set()

    def invalidate_pending(self) -> None:
        self._resolve_token += 1

    def start_resolve(self, pasted_text: str) -> None:
        session = self._require_session()
        inputs = parse_device_resolver_input(pasted_text)
        self.invalidate_pending()
        token = self._resolve_token
        generation = self._graph.generation
        tenant_id = session.tenant_id
        relay = self._progress

        def operation() -> DeviceResolveCompletedPayload:
            devices = GraphDevices(self._graph.graph_client())

            def progress(done: int, total: int) -> None:
                relay.tick.emit(done, total)

            batch = resolve_device_batch(
                inputs,
                devices,
                session,
                tenant_id=tenant_id,
                graph_generation=generation,
                progress=progress,
            )
            return DeviceResolveCompletedPayload(batch=batch, resolve_token=token)

        worker = _DeviceWorker(
            operation,
            kind="resolve",
            token=token,
            generation=generation,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._resolve_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._resolve_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    @pyqtSlot(object, object)
    def _resolve_done(self, worker: _DeviceWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._resolve_token:
            return
        if not isinstance(value, DeviceResolveCompletedPayload):
            return
        if value.batch.graph_generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        if session.tenant_id.casefold() != value.batch.tenant_id.casefold():
            return
        self.resolve_completed.emit(value)

    @pyqtSlot(object, str)
    def _resolve_error(self, worker: _DeviceWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._resolve_token:
            return
        if worker.generation != self._graph.generation:
            return
        self.resolve_failed.emit(message)

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before resolving devices.")
        return session
