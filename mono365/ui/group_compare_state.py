"""Async controller for Compare User Groups (read-only)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.resolution import resolve_manual_users
from mono365.graph.group_membership_read import read_direct_group_memberships
from mono365.graph.models import LiveUser
from mono365.graph.session import GraphSessionService
from mono365.tools.group_compare import (
    GroupComparisonResult,
    compare_group_memberships,
    membership_set_from_live,
)

logger = logging.getLogger(__name__)


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _CompareWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        resolve_slot: int | None = None,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.kind = kind
        self.token = token
        self.generation = generation
        self.resolve_slot = resolve_slot

    def run(self) -> None:
        try:
            value = self._operation()
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Compare worker failed (%s)", self.kind)
            self.signals.failed.emit(
                self,
                "Compare user groups failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


@dataclass(frozen=True, slots=True)
class CompareCompletedPayload:
    result: GroupComparisonResult
    graph_generation: int
    tenant_id: str
    user1_object_id: str
    user2_object_id: str
    compare_token: int


@dataclass(frozen=True, slots=True)
class UserResolvePayload:
    slot: int
    live: LiveUser | None
    message: str | None
    input_token: str
    graph_generation: int


class GroupCompareController(QObject):
    compare_completed = pyqtSignal(object)
    compare_failed = pyqtSignal(str)
    user_resolve_completed = pyqtSignal(object)
    user_resolve_failed = pyqtSignal(int, str)

    def __init__(
        self,
        graph_service: GraphSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._compare_token = 0
        self._resolve_tokens: dict[int, int] = {1: 0, 2: 0}
        self._workers: set[_CompareWorker] = set()

    def resolve_user(self, slot: int, identifier: str) -> None:
        if slot not in self._resolve_tokens:
            raise ValueError("Invalid user slot.")
        self._require_session()
        self._resolve_tokens[slot] += 1
        token = self._resolve_tokens[slot]
        generation = self._graph.generation

        def operation() -> UserResolvePayload:
            users = self._graph.graph_users()
            target = resolve_manual_users((identifier,), users)[0]
            if not target.is_resolved or target.live_user is None:
                return UserResolvePayload(
                    slot=slot,
                    live=None,
                    message=target.resolution_error or "User could not be resolved.",
                    input_token=identifier,
                    graph_generation=generation,
                )
            return UserResolvePayload(
                slot=slot,
                live=target.live_user,
                message=None,
                input_token=target.input_token or identifier,
                graph_generation=generation,
            )

        self._start_worker(
            operation,
            kind="resolve_user",
            token=token,
            generation=generation,
            resolve_slot=slot,
            done=self._resolve_done,
            error=self._resolve_error,
        )

    def fetch_user_by_id(
        self,
        slot: int,
        object_id: str,
        *,
        input_token: str,
        search_generation: int,
        search_tenant_id: str,
    ) -> None:
        session = self._require_session()
        if (
            self._graph.generation != search_generation
            or session.tenant_id.casefold() != search_tenant_id.casefold()
        ):
            raise ValueError(
                "Graph session changed before the user could be confirmed."
            )
        if slot not in self._resolve_tokens:
            raise ValueError("Invalid user slot.")
        self._resolve_tokens[slot] += 1
        token = self._resolve_tokens[slot]
        generation = self._graph.generation

        def operation() -> UserResolvePayload:
            users = self._graph.graph_users()
            live = users.get(object_id)
            return UserResolvePayload(
                slot=slot,
                live=live,
                message=None,
                input_token=input_token,
                graph_generation=generation,
            )

        self._start_worker(
            operation,
            kind="resolve_user",
            token=token,
            generation=generation,
            resolve_slot=slot,
            done=self._resolve_done,
            error=self._resolve_error,
        )

    def start_compare(self, user1: LiveUser, user2: LiveUser) -> None:
        session = self._require_session()
        if user1.id.casefold() == user2.id.casefold():
            raise ValueError("Select two different users to compare.")
        self._compare_token += 1
        token = self._compare_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> CompareCompletedPayload:
            client = self._graph.graph_client()
            read1 = read_direct_group_memberships(client, user1.id)
            read2 = read_direct_group_memberships(client, user2.id)
            set1 = membership_set_from_live(
                user1,
                read1.groups,
                membership_complete=read1.membership_complete,
                metadata_complete=read1.metadata_complete,
            )
            set2 = membership_set_from_live(
                user2,
                read2.groups,
                membership_complete=read2.membership_complete,
                metadata_complete=read2.metadata_complete,
            )
            result = compare_group_memberships(set1, set2)
            return CompareCompletedPayload(
                result=result,
                graph_generation=generation,
                tenant_id=tenant_id,
                user1_object_id=user1.id,
                user2_object_id=user2.id,
                compare_token=token,
            )

        self._start_worker(
            operation,
            kind="compare",
            token=token,
            generation=generation,
            resolve_slot=None,
            done=self._compare_done,
            error=self._compare_error,
        )

    def _start_worker(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        resolve_slot: int | None,
        done: Callable,
        error: Callable,
    ) -> None:
        worker = _CompareWorker(
            operation,
            kind=kind,
            token=token,
            generation=generation,
            resolve_slot=resolve_slot,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(done, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(error, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)

    @pyqtSlot(object, object)
    def _compare_done(self, worker: _CompareWorker, value: object) -> None:
        self._workers.discard(worker)
        if worker.token != self._compare_token:
            return
        if not isinstance(value, CompareCompletedPayload):
            return
        if value.graph_generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.compare_completed.emit(value)

    @pyqtSlot(object, str)
    def _compare_error(self, worker: _CompareWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._compare_token:
            return
        if worker.generation != self._graph.generation:
            return
        self.compare_failed.emit(message)

    @pyqtSlot(object, object)
    def _resolve_done(self, worker: _CompareWorker, value: object) -> None:
        self._workers.discard(worker)
        slot = worker.resolve_slot
        if slot is None:
            return
        if worker.token != self._resolve_tokens.get(slot, 0):
            return
        if not isinstance(value, UserResolvePayload):
            return
        if value.graph_generation != self._graph.generation:
            return
        self.user_resolve_completed.emit(value)

    @pyqtSlot(object, str)
    def _resolve_error(self, worker: _CompareWorker, message: str) -> None:
        self._workers.discard(worker)
        slot = worker.resolve_slot
        if slot is None:
            return
        if worker.token != self._resolve_tokens.get(slot, 0):
            return
        if worker.generation != self._graph.generation:
            return
        self.user_resolve_failed.emit(slot, message)

    def invalidate_pending(self) -> None:
        self._compare_token += 1
        for slot in self._resolve_tokens:
            self._resolve_tokens[slot] += 1

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before using Tools.")
        return session
