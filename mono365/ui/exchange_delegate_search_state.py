"""Async live Graph user search for Exchange delegate selection."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.graph.models import LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.users import GraphUsers

logger = logging.getLogger(__name__)

LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS = 300
LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS = 2
LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS = 25


@dataclass(frozen=True, slots=True)
class ExchangeDelegateSearchPayload:
    candidates: tuple[LiveUser, ...]
    query: str
    tenant_id: str
    graph_generation: int
    search_token: int


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _SearchWorker(QRunnable):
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
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Exchange delegate user search failed")
            self.signals.failed.emit(
                self,
                "User search failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


class ExchangeDelegateSearchController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)

    def __init__(
        self,
        graph_service: GraphSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._search_token = 0
        self._workers: set[_SearchWorker] = set()

    def search_users(self, query: str) -> None:
        session = self._require_session()
        needle = query.strip()
        if len(needle) < LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS:
            raise ValueError("Enter at least 2 characters.")
        self._search_token += 1
        token = self._search_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> ExchangeDelegateSearchPayload:
            client = self._graph.graph_client()
            users_api = GraphUsers(client)
            candidates = users_api.find_assisted_candidates(
                needle,
                limit=LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS,
            )
            return ExchangeDelegateSearchPayload(
                candidates=candidates,
                query=needle,
                tenant_id=tenant_id,
                graph_generation=generation,
                search_token=token,
            )

        worker = _SearchWorker(
            operation,
            token=token,
            generation=generation,
            tenant_id=tenant_id,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._search_done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._search_failed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def invalidate_pending(self) -> None:
        self._search_token += 1

    @pyqtSlot(object, object)
    def _search_done(self, worker: _SearchWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, ExchangeDelegateSearchPayload):
            return
        if worker.token != self._search_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.search_completed.emit(value)

    @pyqtSlot(object, str)
    def _search_failed(self, worker: _SearchWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._search_token:
            return
        if not self._worker_context_ok(worker):
            return
        self.search_failed.emit(message)

    def _worker_context_ok(self, worker: _SearchWorker) -> bool:
        if worker.generation != self._graph.generation:
            return False
        session = self._graph.session
        if session is None:
            return False
        return session.tenant_id.casefold() == worker.tenant_id.casefold()

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before searching users.")
        return session
