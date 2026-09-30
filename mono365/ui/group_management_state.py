"""Async group search for manage group memberships."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.offboarding_inventory import GroupMembershipInventory
from mono365.graph.groups import list_all_groups, search_groups_by_display_name_prefix
from mono365.graph.session import GraphSessionService
from mono365.tools.group_compare import (
    GroupCopyEligibility,
    copy_eligibility_for_add,
    copy_status_label,
)

logger = logging.getLogger(__name__)


class GroupSearchPanel(str, Enum):
    ADD = "add"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True)
class GroupSearchRow:
    group_id: str
    display_name: str
    status_label: str
    eligibility: GroupCopyEligibility
    manageable: bool
    classification_label: str


@dataclass(frozen=True, slots=True)
class GroupSearchCompletedPayload:
    panel: GroupSearchPanel
    rows: tuple[GroupSearchRow, ...]
    complete: bool
    query: str
    graph_generation: int
    tenant_id: str
    search_token: int


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _GroupSearchWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        panel: GroupSearchPanel,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.kind = kind
        self.token = token
        self.generation = generation
        self.panel = panel

    def run(self) -> None:
        try:
            value = self._operation()
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Group search worker failed (%s)", self.kind)
            self.signals.failed.emit(
                self,
                "Group search failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)


def _rows_from_inventory(
    groups: tuple[GroupMembershipInventory, ...],
    *,
    exchange_connected: bool,
) -> tuple[GroupSearchRow, ...]:
    rows: list[GroupSearchRow] = []
    for group in groups:
        eligibility = copy_eligibility_for_add(group)
        manageable = eligibility in {
            GroupCopyEligibility.GRAPH_COPYABLE,
            GroupCopyEligibility.EXCHANGE_MANAGED,
        }
        rows.append(
            GroupSearchRow(
                group_id=group.group_id,
                display_name=group.display_name,
                status_label=group.status_label,
                eligibility=eligibility,
                manageable=manageable,
                classification_label=copy_status_label(
                    eligibility,
                    exchange_connected=exchange_connected,
                ),
            )
        )
    return tuple(rows)


class GroupSearchController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(object, str)

    def __init__(
        self,
        graph_service: GraphSessionService,
        *,
        exchange_connected: Callable[[], bool] | None = None,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph_service
        self._exchange_connected = exchange_connected or (lambda: True)
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._tokens: dict[GroupSearchPanel, int] = {
            GroupSearchPanel.ADD: 0,
            GroupSearchPanel.REMOVE: 0,
        }
        self._workers: set[_GroupSearchWorker] = set()

    def search(self, panel: GroupSearchPanel, query: str) -> None:
        session = self._require_session()
        self._tokens[panel] += 1
        token = self._tokens[panel]
        generation = self._graph.generation
        tenant_id = session.tenant_id
        needle = query.strip()

        def operation() -> GroupSearchCompletedPayload:
            client = self._graph.graph_client()
            if not needle:
                raise ValueError("Enter a display name prefix to search.")
            groups, complete = search_groups_by_display_name_prefix(client, needle)
            return GroupSearchCompletedPayload(
                panel=panel,
                rows=_rows_from_inventory(
                    groups,
                    exchange_connected=self._exchange_connected(),
                ),
                complete=complete,
                query=needle,
                graph_generation=generation,
                tenant_id=tenant_id,
                search_token=token,
            )

        self._start(operation, panel=panel, token=token, generation=generation)

    def show_all(self, panel: GroupSearchPanel) -> None:
        session = self._require_session()
        self._tokens[panel] += 1
        token = self._tokens[panel]
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> GroupSearchCompletedPayload:
            client = self._graph.graph_client()
            groups, complete = list_all_groups(client)
            return GroupSearchCompletedPayload(
                panel=panel,
                rows=_rows_from_inventory(
                    groups,
                    exchange_connected=self._exchange_connected(),
                ),
                complete=complete,
                query="",
                graph_generation=generation,
                tenant_id=tenant_id,
                search_token=token,
            )

        self._start(operation, panel=panel, token=token, generation=generation)

    def _start(
        self,
        operation: Callable[[], GroupSearchCompletedPayload],
        *,
        panel: GroupSearchPanel,
        token: int,
        generation: int,
    ) -> None:
        worker = _GroupSearchWorker(
            operation,
            kind="search",
            token=token,
            generation=generation,
            panel=panel,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._done,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    @pyqtSlot(object, object)
    def _done(self, worker: _GroupSearchWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, GroupSearchCompletedPayload):
            return
        if worker.token != self._tokens.get(value.panel):
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.search_completed.emit(value)

    @pyqtSlot(object, str)
    def _error(self, worker: _GroupSearchWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._tokens.get(worker.panel):
            return
        self.search_failed.emit(worker.panel, message)

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before searching groups.")
        return session
