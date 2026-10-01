"""Async read-only state for Manage Access Packages."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from enum import Enum

from PyQt6.QtCore import QObject, Qt, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
    policy_status_label,
)
from mono365.graph.access_packages import (
    AccessPackageAssignmentInfo,
    AccessPackageCatalogRow,
    discover_delivered_assignments_for_user,
    fetch_all_access_package_catalog_rows,
    search_access_package_catalog_rows,
)
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity

logger = logging.getLogger(__name__)

MAX_ACCESS_PACKAGE_INVENTORY_WORKERS = 4
LIVE_ACCESS_PACKAGE_SEARCH_DEBOUNCE_MS = 300


class AccessPackageSearchMode(str, Enum):
    LIVE = "live"
    SHOW_ALL = "show_all"


@dataclass(frozen=True, slots=True)
class AccessPackageAssignSearchRow:
    access_package_id: str
    package_display_name: str
    policy_id: str
    policy_display_name: str
    policy_kind: AccessPackagePolicyKind
    policy_type_label: str
    expiration_summary: str | None
    is_hidden: bool
    selectable: bool
    assigned_user_count: int
    selected_user_count: int


@dataclass(frozen=True, slots=True)
class AccessPackageUserAssignment:
    object_id: str
    display_name: str
    assignment: AccessPackageAssignmentInfo


@dataclass(frozen=True, slots=True)
class AccessPackageRemoveUnionRow:
    access_package_id: str
    display_name: str
    assigned_user_count: int
    selected_user_count: int
    policy_summary: str
    policy_tooltip: str
    ambiguous: bool
    assignments_by_user: tuple[AccessPackageUserAssignment, ...]


@dataclass(frozen=True, slots=True)
class AccessPackageSearchPayload:
    catalog_rows: tuple[AccessPackageCatalogRow, ...]
    query: str
    complete: bool
    tenant_id: str
    graph_generation: int
    search_token: int
    mode: AccessPackageSearchMode


@dataclass(frozen=True, slots=True)
class AccessPackageInventoryPayload:
    users: tuple[TargetIdentity, ...]
    user_signature: tuple[str, ...]
    union_rows: tuple[AccessPackageRemoveUnionRow, ...]
    per_user_assignments: dict[str, tuple[AccessPackageAssignmentInfo, ...]]
    complete: bool
    error: str | None
    tenant_id: str
    graph_generation: int
    inventory_token: int
    users_completed: int
    users_total: int


def user_set_signature(users: tuple[TargetIdentity, ...]) -> tuple[str, ...]:
    return tuple(identity.stable_identifier.casefold() for identity in users)


def delivered_counts_by_package(
    users: tuple[TargetIdentity, ...],
    per_user_assignments: dict[str, tuple[AccessPackageAssignmentInfo, ...]],
) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for identity in users:
        key = identity.stable_identifier.casefold()
        seen_packages: set[str] = set()
        for item in per_user_assignments.get(key, ()):
            package_key = item.access_package_id.casefold()
            if package_key in seen_packages:
                continue
            seen_packages.add(package_key)
            counts[package_key] += 1
    return dict(counts)


def assign_rows_from_catalog(
    catalog: tuple[AccessPackageCatalogRow, ...],
    *,
    show_unavailable: bool,
    delivered_counts: dict[str, int],
    selected_user_count: int,
) -> tuple[AccessPackageAssignSearchRow, ...]:
    rows: list[AccessPackageAssignSearchRow] = []
    for package_row in catalog:
        package = package_row.package
        package_key = package.access_package_id.casefold()
        assigned = delivered_counts.get(package_key, 0)
        for policy in package_row.policies:
            kind = classify_assignment_policy(policy.policy_record)
            if not show_unavailable and kind is not AccessPackagePolicyKind.DIRECT_ASSIGNMENT:
                continue
            selectable = kind is AccessPackagePolicyKind.DIRECT_ASSIGNMENT
            rows.append(
                AccessPackageAssignSearchRow(
                    access_package_id=package.access_package_id,
                    package_display_name=package.display_name,
                    policy_id=policy.policy_id,
                    policy_display_name=policy.display_name,
                    policy_kind=kind,
                    policy_type_label=policy_status_label(kind),
                    expiration_summary=policy.expiration_summary,
                    is_hidden=package.is_hidden,
                    selectable=selectable,
                    assigned_user_count=assigned,
                    selected_user_count=selected_user_count,
                )
            )
    return tuple(rows)


def build_remove_union_rows(
    users: tuple[TargetIdentity, ...],
    per_user_assignments: dict[str, tuple[AccessPackageAssignmentInfo, ...]],
) -> tuple[AccessPackageRemoveUnionRow, ...]:
    selected_count = len(users)
    package_ids: dict[str, str] = {}
    package_names: dict[str, str] = {}
    users_with_package: dict[str, set[str]] = defaultdict(set)
    ambiguous_packages: set[str] = set()
    assignments_by_package_user: dict[str, dict[str, AccessPackageAssignmentInfo]] = (
        defaultdict(dict)
    )

    for identity in users:
        user_key = identity.stable_identifier.casefold()
        by_package: dict[str, list[AccessPackageAssignmentInfo]] = defaultdict(list)
        for item in per_user_assignments.get(user_key, ()):
            package_key = item.access_package_id.casefold()
            package_ids[package_key] = item.access_package_id
            package_names[package_key] = item.package_display_name
            by_package[package_key].append(item)
        for package_key, items in by_package.items():
            if len(items) > 1:
                ambiguous_packages.add(package_key)
                continue
            users_with_package[package_key].add(user_key)
            assignments_by_package_user[package_key][user_key] = items[0]

    ordered_keys = sorted(
        package_ids.keys(),
        key=lambda key: package_names.get(key, key).casefold(),
    )
    union: list[AccessPackageRemoveUnionRow] = []
    for package_key in ordered_keys:
        assigned_count = len(users_with_package.get(package_key, set()))
        if package_key in ambiguous_packages:
            union.append(
                AccessPackageRemoveUnionRow(
                    access_package_id=package_ids[package_key],
                    display_name=package_names[package_key],
                    assigned_user_count=assigned_count,
                    selected_user_count=selected_count,
                    policy_summary="Ambiguous",
                    policy_tooltip=(
                        "Multiple delivered assignments exist for at least one "
                        "selected user. Mono365 will not guess which assignment "
                        "to remove."
                    ),
                    ambiguous=True,
                    assignments_by_user=(),
                )
            )
            continue
        user_rows: list[AccessPackageUserAssignment] = []
        policy_labels: list[str] = []
        for identity in users:
            user_key = identity.stable_identifier.casefold()
            item = assignments_by_package_user.get(package_key, {}).get(user_key)
            if item is None:
                continue
            label = item.policy_display_name or item.policy_id or "—"
            policy_labels.append(label)
            user_rows.append(
                AccessPackageUserAssignment(
                    object_id=identity.stable_identifier,
                    display_name=identity.display_label,
                    assignment=item,
                )
            )
        unique_labels = {value.casefold() for value in policy_labels if value}
        if len(unique_labels) <= 1:
            policy_summary = policy_labels[0] if policy_labels else "—"
            policy_tooltip = "\n".join(
                f"{row.display_name} — {row.assignment.policy_display_name or '—'}"
                for row in user_rows
            )
        else:
            policy_summary = "Multiple policies"
            policy_tooltip = "\n".join(
                f"{row.display_name} — {row.assignment.policy_display_name or '—'}"
                for row in user_rows
            )
        union.append(
            AccessPackageRemoveUnionRow(
                access_package_id=package_ids[package_key],
                display_name=package_names[package_key],
                assigned_user_count=assigned_count,
                selected_user_count=selected_count,
                policy_summary=policy_summary,
                policy_tooltip=policy_tooltip,
                ambiguous=False,
                assignments_by_user=tuple(user_rows),
            )
        )
    return tuple(union)


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)
    progress = pyqtSignal(object, int, int)


class _AccessPackageWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        kind: str,
        token: int,
        generation: int,
        tenant_id: str,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation
        self.kind = kind
        self.token = token
        self.generation = generation
        self.tenant_id = tenant_id
        self._on_progress = on_progress

    def run(self) -> None:
        try:
            value = self._operation()
        except ValueError as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Access package worker failed (%s)", self.kind)
            self.signals.failed.emit(
                self,
                "Access package read failed because of an unexpected internal error.",
            )
        else:
            self.signals.completed.emit(self, value)

    def report_progress(self, completed: int, total: int) -> None:
        if self._on_progress is not None:
            self._on_progress(completed, total)
        self.signals.progress.emit(self, completed, total)


class AccessPackageManagementController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)
    inventory_completed = pyqtSignal(object)
    inventory_failed = pyqtSignal(str)
    inventory_progress = pyqtSignal(int, int)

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
        self._inventory_token = 0
        self._workers: set[_AccessPackageWorker] = set()

    def search(self, query: str) -> None:
        session = self._require_session()
        self._search_token += 1
        token = self._search_token
        generation = self._graph.generation
        tenant_id = session.tenant_id
        needle = query.strip()
        if not needle:
            raise ValueError("Enter a search term.")

        def operation() -> AccessPackageSearchPayload:
            client = self._graph.graph_client()
            catalog, complete = search_access_package_catalog_rows(client, needle)
            return AccessPackageSearchPayload(
                catalog_rows=catalog,
                query=needle,
                complete=complete,
                tenant_id=tenant_id,
                graph_generation=generation,
                search_token=token,
                mode=AccessPackageSearchMode.LIVE,
            )

        self._start(operation, token=token, generation=generation, tenant_id=tenant_id)

    def show_all(self) -> None:
        session = self._require_session()
        self._search_token += 1
        token = self._search_token
        generation = self._graph.generation
        tenant_id = session.tenant_id

        def operation() -> AccessPackageSearchPayload:
            client = self._graph.graph_client()
            catalog, complete = fetch_all_access_package_catalog_rows(client)
            return AccessPackageSearchPayload(
                catalog_rows=catalog,
                query="",
                complete=complete,
                tenant_id=tenant_id,
                graph_generation=generation,
                search_token=token,
                mode=AccessPackageSearchMode.SHOW_ALL,
            )

        self._start(operation, token=token, generation=generation, tenant_id=tenant_id)

    def load_inventory(self, users: tuple[TargetIdentity, ...]) -> None:
        session = self._require_session()
        self._inventory_token += 1
        token = self._inventory_token
        generation = self._graph.generation
        tenant_id = session.tenant_id
        signature = user_set_signature(users)
        total = len(users)

        def operation_with_progress() -> AccessPackageInventoryPayload:
            client = self._graph.graph_client()
            per_user: dict[str, tuple[AccessPackageAssignmentInfo, ...]] = {}
            errors: list[str] = []
            complete_overall = True
            completed = 0

            def discover_one(identity: TargetIdentity) -> tuple[str, object]:
                items, complete, error = discover_delivered_assignments_for_user(
                    client,
                    identity.stable_identifier,
                )
                return identity.stable_identifier.casefold(), (items, complete, error)

            with ThreadPoolExecutor(
                max_workers=MAX_ACCESS_PACKAGE_INVENTORY_WORKERS
            ) as executor:
                futures = {
                    executor.submit(discover_one, identity): identity
                    for identity in users
                }
                for future in as_completed(futures):
                    user_key, result = future.result()
                    items, complete, error = result
                    per_user[user_key] = items
                    if error:
                        errors.append(error)
                        complete_overall = False
                    if not complete:
                        complete_overall = False
                    completed += 1
                    worker.signals.progress.emit(worker, completed, total)
            union_rows = build_remove_union_rows(users, per_user)
            error_text = errors[0] if errors else None
            if not complete_overall and error_text is None:
                error_text = (
                    "Current Access Package assignments could not be read completely."
                )
            return AccessPackageInventoryPayload(
                users=users,
                user_signature=signature,
                union_rows=union_rows,
                per_user_assignments=per_user,
                complete=complete_overall and not errors,
                error=error_text,
                tenant_id=tenant_id,
                graph_generation=generation,
                inventory_token=token,
                users_completed=completed,
                users_total=total,
            )

        worker = _AccessPackageWorker(
            operation_with_progress,
            kind="inventory",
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
        worker.signals.progress.connect(
            self._inventory_progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    def invalidate_pending(self) -> None:
        self._search_token += 1
        self._inventory_token += 1

    def _start(
        self,
        operation: Callable[[], AccessPackageSearchPayload],
        *,
        token: int,
        generation: int,
        tenant_id: str,
    ) -> None:
        worker = _AccessPackageWorker(
            operation,
            kind="search",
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
            self._search_error,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(worker)

    @pyqtSlot(object, object)
    def _search_done(self, worker: _AccessPackageWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, AccessPackageSearchPayload):
            return
        if worker.token != self._search_token:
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
    def _search_error(self, worker: _AccessPackageWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._search_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        if session.tenant_id.casefold() != worker.tenant_id.casefold():
            return
        self.search_failed.emit(message)

    @pyqtSlot(object, object)
    def _inventory_done(self, worker: _AccessPackageWorker, value: object) -> None:
        self._workers.discard(worker)
        if not isinstance(value, AccessPackageInventoryPayload):
            return
        if worker.token != self._inventory_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        if session.tenant_id.casefold() != value.tenant_id.casefold():
            return
        self.inventory_completed.emit(value)

    @pyqtSlot(object, str)
    def _inventory_error(self, worker: _AccessPackageWorker, message: str) -> None:
        self._workers.discard(worker)
        if worker.token != self._inventory_token:
            return
        if worker.generation != self._graph.generation:
            return
        session = self._graph.session
        if session is None:
            return
        if session.tenant_id.casefold() != worker.tenant_id.casefold():
            return
        self.inventory_failed.emit(message)

    @pyqtSlot(object, int, int)
    def _inventory_progress(
        self,
        worker: _AccessPackageWorker,
        completed: int,
        total: int,
    ) -> None:
        if worker.token != self._inventory_token:
            return
        self.inventory_progress.emit(completed, total)

    def _require_session(self):
        session = self._graph.session
        if session is None:
            raise ValueError(
                "Connect to Microsoft Graph before managing access packages."
            )
        return session
