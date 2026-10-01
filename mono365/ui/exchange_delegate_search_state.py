"""Async Exchange Online ANR search for shared mailbox delegates."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import ExchangeDelegateSearchResult, ExchangeSessionStatus
from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.shared_mailbox_permissions import search_delegate_recipients
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphNotConnectedError, GraphNotFoundError, GraphRequestError
from mono365.graph.session import GraphSessionService
from mono365.graph.users import GraphUsers

logger = logging.getLogger(__name__)

LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS = 300
LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS = 2
LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS = 25


@dataclass(frozen=True, slots=True)
class ExchangeDelegateSearchPayload:
    candidates: tuple[ExchangeDelegateSearchResult, ...]
    query: str
    tenant_id: str
    exchange_epoch: int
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
        exchange_epoch: int,
        tenant_id: str,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.token = token
        self.exchange_epoch = exchange_epoch
        self.tenant_id = tenant_id

    def run(self) -> None:
        try:
            value = self._operation()
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except ExchangeError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Exchange delegate recipient search failed")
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
        exchange: ExchangeSessionService,
        graph_service: GraphSessionService | None = None,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._exchange = exchange
        self._graph = graph_service
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._search_token = 0
        self._workers: set[_SearchWorker] = set()

    def search_users(self, query: str) -> None:
        needle = query.strip()
        if len(needle) < LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS:
            raise ValueError("Enter at least 2 characters.")
        tenant_id = self._require_exchange_tenant()
        epoch = self._exchange.lifecycle_epoch
        self._search_token += 1
        token = self._search_token
        graph = self._graph

        def operation() -> ExchangeDelegateSearchPayload:
            if self._exchange.lifecycle_epoch != epoch:
                raise ValueError("Exchange session changed.")
            candidates = search_delegate_recipients(
                self._exchange.worker_client(),
                needle,
                limit=LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS,
            )
            enriched = _enrich_with_graph(candidates, graph)
            return ExchangeDelegateSearchPayload(
                candidates=enriched,
                query=needle,
                tenant_id=tenant_id,
                exchange_epoch=epoch,
                search_token=token,
            )

        worker = _SearchWorker(
            operation,
            token=token,
            exchange_epoch=epoch,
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
        if worker.exchange_epoch != self._exchange.lifecycle_epoch:
            return False
        if self._exchange.state.status is not ExchangeSessionStatus.CONNECTED:
            return False
        current_tenant = self._current_tenant_id()
        if current_tenant is None:
            return False
        return current_tenant.casefold() == worker.tenant_id.casefold()

    def _require_exchange_tenant(self) -> str:
        tenant_id = self._current_tenant_id()
        if tenant_id is None:
            raise ValueError("Connect Exchange Online before searching users.")
        graph_session = self._graph.session if self._graph is not None else None
        if graph_session is not None:
            if not self._exchange.ensure_connected_for_tenant(graph_session.tenant_id):
                raise ValueError(
                    "Exchange Online is not connected to the current Graph tenant."
                )
            return graph_session.tenant_id
        return tenant_id

    def _current_tenant_id(self) -> str | None:
        if self._exchange.state.status is not ExchangeSessionStatus.CONNECTED:
            return None
        bound = self._exchange.state.bound_graph_tenant_id
        if bound:
            return bound
        connection = self._exchange.state.connection
        if connection is not None:
            return connection.tenant_id
        return None


def _enrich_with_graph(
    candidates: tuple[ExchangeDelegateSearchResult, ...],
    graph: GraphSessionService | None,
) -> tuple[ExchangeDelegateSearchResult, ...]:
    if graph is None:
        return candidates
    session = graph.session
    if session is None or GraphCapability.USERS_READ not in session.granted_capabilities:
        return candidates
    try:
        users_api = GraphUsers(graph.graph_client())
    except GraphNotConnectedError:
        return candidates
    enriched: list[ExchangeDelegateSearchResult] = []
    for candidate in candidates:
        object_id = candidate.external_directory_object_id
        if not object_id:
            enriched.append(candidate)
            continue
        try:
            live = users_api.get(object_id)
        except (GraphNotFoundError, GraphNotConnectedError, GraphRequestError, ValueError):
            enriched.append(candidate)
            continue
        enriched.append(
            replace(
                candidate,
                account_enabled=live.account_enabled,
                user_type=live.user_type,
                display_name=live.display_name or candidate.display_name,
                user_principal_name=live.user_principal_name
                or candidate.user_principal_name,
                primary_smtp_address=live.mail or candidate.primary_smtp_address,
            )
        )
    return tuple(enriched)
