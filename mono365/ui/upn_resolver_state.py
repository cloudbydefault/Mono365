"""Async controller for Resolve UPNs (read-only)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.assisted_resolution import AssistedResolutionResult, rank_assisted_candidates
from mono365.graph.errors import GraphNotFoundError
from mono365.graph.models import LiveUser
from mono365.graph.session import GraphSessionService
from mono365.tools.upn_bulk_suggestions import (
    UpnBulkSuggestionBatch,
    apply_bulk_suggestions,
    discover_bulk_suggestions,
    lookup_assisted_suggestion,
)
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolverInputError,
    apply_assisted_live_user,
    parse_upn_resolver_input,
    resolve_upn_batch,
)

logger = logging.getLogger(__name__)


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _UpnWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        row_id: str | None = None,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.kind = kind
        self.token = token
        self.generation = generation
        self.row_id = row_id

    def run(self) -> None:
        try:
            value = self._operation()
        except UpnResolverInputError as error:
            self.signals.failed.emit(self, str(error))
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("UPN resolver worker failed (%s)", self.kind)
            self.signals.failed.emit(
                self,
                "Resolve UPNs failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


@dataclass(frozen=True, slots=True)
class UpnResolveCompletedPayload:
    batch: UpnResolutionBatch
    resolve_token: int


@dataclass(frozen=True, slots=True)
class UpnAssistedSearchPayload:
    batch_id: str
    row_id: str
    original_input: str
    search_text: str
    result: AssistedResolutionResult
    graph_generation: int
    tenant_id: str
    search_token: int


@dataclass(frozen=True, slots=True)
class UpnAssistedApplyPayload:
    batch: UpnResolutionBatch
    batch_id: str
    tenant_id: str
    row_id: str
    apply_token: int


@dataclass(frozen=True, slots=True)
class UpnBulkSuggestionCompletedPayload:
    batch_id: str
    tenant_id: str
    graph_generation: int
    suggestion_batch: UpnBulkSuggestionBatch
    bulk_search_token: int


@dataclass(frozen=True, slots=True)
class UpnBulkApplyCompletedPayload:
    batch: UpnResolutionBatch
    batch_id: str
    tenant_id: str
    graph_generation: int
    bulk_apply_token: int
    applied_row_ids: frozenset[str]
    failed_messages: dict[str, str]


@dataclass(frozen=True, slots=True)
class UpnBulkSuggestionFailedPayload:
    batch_id: str
    tenant_id: str
    graph_generation: int
    bulk_search_token: int
    message: str


@dataclass(frozen=True, slots=True)
class UpnBulkApplyFailedPayload:
    batch_id: str
    tenant_id: str
    graph_generation: int
    bulk_apply_token: int
    message: str


class _BulkProgressRelays(QObject):
    suggestion = pyqtSignal(int, int)
    apply = pyqtSignal(int, int)


class UpnResolverController(QObject):
    resolve_completed = pyqtSignal(object)
    resolve_failed = pyqtSignal(str)
    assisted_search_completed = pyqtSignal(object)
    assisted_search_failed = pyqtSignal(str, str)
    assisted_apply_completed = pyqtSignal(object)
    assisted_apply_failed = pyqtSignal(str, str)
    bulk_suggestion_progress = pyqtSignal(int, int)
    bulk_suggestion_completed = pyqtSignal(object)
    bulk_suggestion_failed = pyqtSignal(object)
    bulk_apply_progress = pyqtSignal(int, int)
    bulk_apply_completed = pyqtSignal(object)
    bulk_apply_failed = pyqtSignal(object)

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
        self._assisted_search_token = 0
        self._assisted_apply_token = 0
        self._assisted_search_row: dict[int, str] = {}
        self._assisted_search_tenant: dict[int, str] = {}
        self._assisted_apply_row: dict[int, str] = {}
        self._assisted_apply_tenant: dict[int, str] = {}
        self._bulk_search_token = 0
        self._bulk_apply_token = 0
        self._bulk_search_batch: dict[int, str] = {}
        self._bulk_search_tenant: dict[int, str] = {}
        self._bulk_apply_batch: dict[int, str] = {}
        self._bulk_apply_tenant: dict[int, str] = {}
        self._bulk_progress = _BulkProgressRelays()
        self._bulk_progress.suggestion.connect(self.bulk_suggestion_progress.emit)
        self._bulk_progress.apply.connect(self.bulk_apply_progress.emit)
        self._workers: set[_UpnWorker] = set()

    def invalidate_pending(self) -> None:
        """Logically cancel in-flight resolve/assisted work (workers are not stopped)."""
        self._resolve_token += 1
        self._invalidate_assisted_operations()

    def _invalidate_assisted_operations(self) -> None:
        self._assisted_search_token += 1
        self._assisted_apply_token += 1
        self._bulk_search_token += 1
        self._bulk_apply_token += 1
        self._assisted_search_row.clear()
        self._assisted_search_tenant.clear()
        self._assisted_apply_row.clear()
        self._assisted_apply_tenant.clear()
        self._bulk_search_batch.clear()
        self._bulk_search_tenant.clear()
        self._bulk_apply_batch.clear()
        self._bulk_apply_tenant.clear()

    def start_resolve(self, pasted_text: str) -> None:
        session = self._require_session()
        inputs = parse_upn_resolver_input(pasted_text)
        self.invalidate_pending()
        token = self._resolve_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> UpnResolveCompletedPayload:
            users = self._graph.graph_users()
            batch = resolve_upn_batch(
                inputs,
                users,
                tenant_id=tenant_id,
                graph_generation=generation,
            )
            return UpnResolveCompletedPayload(batch=batch, resolve_token=token)

        self._start_worker(
            operation,
            kind="resolve",
            token=token,
            generation=generation,
            row_id=None,
            done=self._resolve_done,
            error=self._resolve_error,
        )

    def start_assisted_search(
        self,
        batch_id: str,
        row_id: str,
        original_input: str,
        search_text: str,
    ) -> None:
        session = self._require_session()
        self._assisted_search_token += 1
        token = self._assisted_search_token
        self._assisted_search_row[token] = row_id
        generation = self._graph.generation
        tenant_id = session.tenant_id
        self._assisted_search_tenant[token] = tenant_id

        def operation() -> UpnAssistedSearchPayload:
            users_api = self._graph.graph_users()
            discovered = users_api.find_assisted_candidates(search_text)
            ranked = rank_assisted_candidates(
                search_text,
                discovered,
                original_input_token=original_input,
            )
            return UpnAssistedSearchPayload(
                batch_id=batch_id,
                row_id=row_id,
                original_input=original_input,
                search_text=search_text,
                result=ranked,
                graph_generation=generation,
                tenant_id=tenant_id,
                search_token=token,
            )

        self._start_worker(
            operation,
            kind="assisted_search",
            token=token,
            generation=generation,
            row_id=row_id,
            done=self._assisted_search_done,
            error=self._assisted_search_error,
        )

    def apply_assisted_selection(
        self,
        batch: UpnResolutionBatch,
        row_id: str,
        object_id: str,
        *,
        search_generation: int,
        search_tenant_id: str,
    ) -> None:
        session = self._require_session()
        if (
            self._graph.generation != search_generation
            or session.tenant_id.casefold() != search_tenant_id.casefold()
        ):
            raise ValueError(
                "Graph session changed before assisted resolution could be applied."
            )
        if (
            batch.graph_generation != search_generation
            or batch.tenant_id.casefold() != search_tenant_id.casefold()
        ):
            raise ValueError(
                "Result batch is no longer valid for the current Graph session."
            )
        self._assisted_apply_token += 1
        token = self._assisted_apply_token
        self._assisted_apply_row[token] = row_id
        self._assisted_apply_tenant[token] = batch.tenant_id
        generation = self._graph.generation

        def operation() -> UpnAssistedApplyPayload:
            users = self._graph.graph_users()
            try:
                live = users.get(object_id)
            except GraphNotFoundError:
                raise ValueError(
                    "The selected user is no longer available in the connected tenant."
                ) from None
            updated = apply_assisted_live_user(batch, row_id, live)
            return UpnAssistedApplyPayload(
                batch=updated,
                batch_id=batch.batch_id,
                tenant_id=batch.tenant_id,
                row_id=row_id,
                apply_token=token,
            )

        self._start_worker(
            operation,
            kind="assisted_apply",
            token=token,
            generation=generation,
            row_id=row_id,
            done=self._assisted_apply_done,
            error=self._assisted_apply_error,
        )

    def start_bulk_assisted_search(self, batch: UpnResolutionBatch) -> None:
        session = self._require_session()
        self._bulk_search_token += 1
        token = self._bulk_search_token
        generation = self._graph.generation
        tenant_id = session.tenant_id
        batch_id = batch.batch_id
        self._bulk_search_batch[token] = batch_id
        self._bulk_search_tenant[token] = tenant_id
        relay = self._bulk_progress

        def operation() -> UpnBulkSuggestionCompletedPayload:
            users_api = self._graph.graph_users()

            def search(row_id: str, original_input: str):
                return lookup_assisted_suggestion(
                    users_api,
                    batch_id=batch_id,
                    row_id=row_id,
                    original_input=original_input,
                )

            def progress(done: int, total: int) -> None:
                relay.suggestion.emit(done, total)

            suggestion_batch = discover_bulk_suggestions(
                batch,
                search,
                progress=progress,
            )
            return UpnBulkSuggestionCompletedPayload(
                batch_id=batch_id,
                tenant_id=tenant_id,
                graph_generation=generation,
                suggestion_batch=suggestion_batch,
                bulk_search_token=token,
            )

        self._start_worker(
            operation,
            kind="bulk_suggestion",
            token=token,
            generation=generation,
            row_id=None,
            done=self._bulk_suggestion_done,
            error=self._bulk_suggestion_error,
        )

    def start_bulk_apply(
        self,
        batch: UpnResolutionBatch,
        suggestion_batch: UpnBulkSuggestionBatch,
        selected_row_ids: frozenset[str],
    ) -> None:
        session = self._require_session()
        if batch.batch_id != suggestion_batch.batch_id:
            raise ValueError("Suggestion results no longer match the current resolve batch.")
        if (
            batch.graph_generation != suggestion_batch.graph_generation
            or batch.tenant_id.casefold() != suggestion_batch.tenant_id.casefold()
        ):
            raise ValueError("Suggestion results are no longer valid for this batch.")
        self._bulk_apply_token += 1
        token = self._bulk_apply_token
        generation = self._graph.generation
        tenant_id = session.tenant_id
        batch_id = batch.batch_id
        self._bulk_apply_batch[token] = batch_id
        self._bulk_apply_tenant[token] = tenant_id
        relay = self._bulk_progress

        def operation() -> UpnBulkApplyCompletedPayload:
            users_api = self._graph.graph_users()

            def fetch_live(object_id: str) -> LiveUser:
                try:
                    return users_api.get(object_id)
                except GraphNotFoundError:
                    raise ValueError(
                        "Selected user is no longer available."
                    ) from None

            def progress(done: int, total: int) -> None:
                relay.apply.emit(done, total)

            outcome = apply_bulk_suggestions(
                batch,
                suggestion_batch,
                selected_row_ids,
                fetch_live,
                progress=progress,
            )
            return UpnBulkApplyCompletedPayload(
                batch=outcome.batch,
                batch_id=batch.batch_id,
                tenant_id=tenant_id,
                graph_generation=generation,
                bulk_apply_token=token,
                applied_row_ids=outcome.applied_row_ids,
                failed_messages=outcome.failed_messages,
            )

        self._start_worker(
            operation,
            kind="bulk_apply",
            token=token,
            generation=generation,
            row_id=None,
            done=self._bulk_apply_done,
            error=self._bulk_apply_error,
        )

    def _start_worker(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        row_id: str | None,
        done: Callable,
        error: Callable,
    ) -> None:
        worker = _UpnWorker(
            operation,
            kind=kind,
            token=token,
            generation=generation,
            row_id=row_id,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(done, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(error, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)

    @pyqtSlot(object, object)
    def _resolve_done(self, worker: _UpnWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._resolve_token:
            return
        if not isinstance(value, UpnResolveCompletedPayload):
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
    def _resolve_error(self, worker: _UpnWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._resolve_token:
            return
        if worker.generation != self._graph.generation:
            return
        self.resolve_failed.emit(message)

    @pyqtSlot(object, object)
    def _assisted_search_done(self, worker: _UpnWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._assisted_search_token:
            return
        if not isinstance(value, UpnAssistedSearchPayload):
            return
        session = self._graph.session
        if session is None:
            return
        if value.graph_generation != self._graph.generation:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.assisted_search_completed.emit(value)

    @pyqtSlot(object, str)
    def _assisted_search_error(self, worker: _UpnWorker, message: str) -> None:
        self._workers.discard(worker)
        row_id = self._assisted_search_row.get(worker.token, worker.row_id or "")
        if worker.token != self._assisted_search_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        expected_tenant = self._assisted_search_tenant.get(worker.token)
        if expected_tenant is None:
            return
        if session.tenant_id.casefold() != expected_tenant.casefold():
            return
        self.assisted_search_failed.emit(row_id, message)

    @pyqtSlot(object, object)
    def _assisted_apply_done(self, worker: _UpnWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._assisted_apply_token:
            return
        if not isinstance(value, UpnAssistedApplyPayload):
            return
        session = self._graph.session
        if session is None:
            return
        if value.batch.graph_generation != self._graph.generation:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.assisted_apply_completed.emit(value)

    @pyqtSlot(object, str)
    def _assisted_apply_error(self, worker: _UpnWorker, message: str) -> None:
        self._workers.discard(worker)
        row_id = self._assisted_apply_row.get(worker.token, worker.row_id or "")
        if worker.token != self._assisted_apply_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        expected_tenant = self._assisted_apply_tenant.get(worker.token)
        if expected_tenant is None:
            return
        if session.tenant_id.casefold() != expected_tenant.casefold():
            return
        self.assisted_apply_failed.emit(row_id, message)

    @pyqtSlot(object, object)
    def _bulk_suggestion_done(self, worker: _UpnWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._bulk_search_token:
            return
        if not isinstance(value, UpnBulkSuggestionCompletedPayload):
            return
        session = self._graph.session
        if session is None:
            return
        if value.graph_generation != self._graph.generation:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.bulk_suggestion_completed.emit(value)

    @pyqtSlot(object, str)
    def _bulk_suggestion_error(self, worker: _UpnWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._bulk_search_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        batch_id = self._bulk_search_batch.get(worker.token)
        expected_tenant = self._bulk_search_tenant.get(worker.token)
        if batch_id is None or expected_tenant is None:
            return
        if session.tenant_id.casefold() != expected_tenant.casefold():
            return
        safe = message.strip() or "Finding suggestions failed."
        self.bulk_suggestion_failed.emit(
            UpnBulkSuggestionFailedPayload(
                batch_id=batch_id,
                tenant_id=expected_tenant,
                graph_generation=worker.generation,
                bulk_search_token=worker.token,
                message=safe,
            )
        )

    @pyqtSlot(object, object)
    def _bulk_apply_done(self, worker: _UpnWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._bulk_apply_token:
            return
        if not isinstance(value, UpnBulkApplyCompletedPayload):
            return
        session = self._graph.session
        if session is None:
            return
        if value.graph_generation != self._graph.generation:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.bulk_apply_completed.emit(value)

    @pyqtSlot(object, str)
    def _bulk_apply_error(self, worker: _UpnWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._bulk_apply_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        batch_id = self._bulk_apply_batch.get(worker.token)
        expected_tenant = self._bulk_apply_tenant.get(worker.token)
        if batch_id is None or expected_tenant is None:
            return
        if session.tenant_id.casefold() != expected_tenant.casefold():
            return
        safe = message.strip() or "Applying suggestions failed."
        self.bulk_apply_failed.emit(
            UpnBulkApplyFailedPayload(
                batch_id=batch_id,
                tenant_id=expected_tenant,
                graph_generation=worker.generation,
                bulk_apply_token=worker.token,
                message=safe,
            )
        )

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before resolving users.")
        return session
