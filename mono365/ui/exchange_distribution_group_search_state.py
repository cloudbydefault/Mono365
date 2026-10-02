"""Async Exchange Online ANR search for distribution lists."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.exchange.distribution_group_permissions import (
    list_distribution_groups,
    search_distribution_groups,
)
from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import (
    ExchangeDistributionGroupSearchResult,
    ExchangeSessionStatus,
)
from mono365.exchange.session import ExchangeSessionService

logger = logging.getLogger(__name__)

LIVE_DISTRIBUTION_GROUP_SEARCH_DEBOUNCE_MS = 300
LIVE_DISTRIBUTION_GROUP_SEARCH_MIN_CHARS = 2
LIVE_DISTRIBUTION_GROUP_SEARCH_MAX_RESULTS = 25


@dataclass(frozen=True, slots=True)
class ExchangeDistributionGroupSearchPayload:
    candidates: tuple[ExchangeDistributionGroupSearchResult, ...]
    query: str
    tenant_id: str
    exchange_epoch: int
    search_token: int
    list_all: bool = False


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
            logger.exception("Distribution list search failed")
            self.signals.failed.emit(
                self,
                "Distribution list search failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


class ExchangeDistributionGroupSearchController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)

    def __init__(
        self,
        exchange: ExchangeSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._exchange = exchange
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._search_token = 0
        self._workers: set[_SearchWorker] = set()

    def search_groups(self, query: str) -> None:
        needle = query.strip()
        if len(needle) < LIVE_DISTRIBUTION_GROUP_SEARCH_MIN_CHARS:
            raise ValueError("Enter at least 2 characters.")
        tenant_id = self._require_exchange_tenant()
        epoch = self._exchange.lifecycle_epoch
        self._search_token += 1
        token = self._search_token

        def operation() -> ExchangeDistributionGroupSearchPayload:
            if self._exchange.lifecycle_epoch != epoch:
                raise ValueError("Exchange session changed.")
            candidates = search_distribution_groups(
                self._exchange.worker_client(),
                needle,
                limit=LIVE_DISTRIBUTION_GROUP_SEARCH_MAX_RESULTS,
            )
            return ExchangeDistributionGroupSearchPayload(
                candidates=candidates,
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

    def load_all_groups(self) -> None:
        tenant_id = self._require_exchange_tenant()
        epoch = self._exchange.lifecycle_epoch
        self._search_token += 1
        token = self._search_token

        def operation() -> ExchangeDistributionGroupSearchPayload:
            if self._exchange.lifecycle_epoch != epoch:
                raise ValueError("Exchange session changed.")
            candidates = list_distribution_groups(self._exchange.worker_client())
            return ExchangeDistributionGroupSearchPayload(
                candidates=candidates,
                query="",
                tenant_id=tenant_id,
                exchange_epoch=epoch,
                search_token=token,
                list_all=True,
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
        if not isinstance(value, ExchangeDistributionGroupSearchPayload):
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
            raise ValueError("Connect Exchange Online before searching distribution lists.")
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
