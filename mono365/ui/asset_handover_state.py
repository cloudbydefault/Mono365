"""Async read-only user and Intune device search for Asset Handover."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.asset_handover.search import (
    GraphUnavailable,
    load_employee_profile,
    search_employees,
    search_managed_devices,
)
from mono365.graph.session import GraphSessionService

logger = logging.getLogger(__name__)

LIVE_HANDOVER_SEARCH_DEBOUNCE_MS = 300
LIVE_HANDOVER_SEARCH_MIN_CHARS = 2


class _Signals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _Worker(QRunnable):
    def __init__(self, operation: Callable[[], object], *, kind: str, token: int) -> None:
        super().__init__()
        self.signals = _Signals()
        self._operation = operation
        self.kind = kind
        self.token = token

    def run(self) -> None:
        try:
            value = self._operation()
        except GraphUnavailable as error:
            self.signals.failed.emit(self, str(error))
        except Exception:
            logger.exception("Asset Handover %s search failed", self.kind)
            self.signals.failed.emit(
                self,
                "Live search is unavailable. Enter details manually.",
            )
        else:
            self.signals.completed.emit(self, value)


class AssetHandoverSearchController(QObject):
    users_ready = pyqtSignal(object, int)
    devices_ready = pyqtSignal(object, int)
    profile_ready = pyqtSignal(object, int)
    failed = pyqtSignal(str, str)

    def __init__(
        self,
        graph: GraphSessionService | None,
        *,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._graph = graph
        self._pool = QThreadPool.globalInstance()
        self._user_token = 0
        self._device_token = 0
        self._profile_token = 0

    def search_users(self, query: str) -> int:
        self._user_token += 1
        token = self._user_token
        worker = _Worker(
            lambda: search_employees(self._graph, query),
            kind="users",
            token=token,
        )
        worker.signals.completed.connect(self._on_users, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(self._on_failed, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)
        return token

    def search_devices(self, query: str) -> int:
        self._device_token += 1
        token = self._device_token
        worker = _Worker(
            lambda: search_managed_devices(self._graph, query),
            kind="devices",
            token=token,
        )
        worker.signals.completed.connect(
            self._on_devices, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.failed.connect(self._on_failed, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)
        return token

    def invalidate_pending(self) -> None:
        self._user_token += 1
        self._device_token += 1
        self._profile_token += 1

    def load_profile(self, object_id: str) -> int:
        self._profile_token += 1
        token = self._profile_token
        worker = _Worker(
            lambda: load_employee_profile(self._graph, object_id),
            kind="profile",
            token=token,
        )
        worker.signals.completed.connect(
            self._on_profile, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.failed.connect(self._on_failed, Qt.ConnectionType.QueuedConnection)
        self._pool.start(worker)
        return token

    @pyqtSlot(object, object)
    def _on_users(self, worker: object, value: object) -> None:
        if getattr(worker, "token", 0) != self._user_token:
            return
        self.users_ready.emit(value, self._user_token)

    @pyqtSlot(object, object)
    def _on_devices(self, worker: object, value: object) -> None:
        if getattr(worker, "token", 0) != self._device_token:
            return
        self.devices_ready.emit(value, self._device_token)

    @pyqtSlot(object, object)
    def _on_profile(self, worker: object, value: object) -> None:
        if getattr(worker, "token", 0) != self._profile_token:
            return
        self.profile_ready.emit(value, self._profile_token)

    @pyqtSlot(object, str)
    def _on_failed(self, worker: object, message: str) -> None:
        kind = getattr(worker, "kind", "search")
        token = getattr(worker, "token", 0)
        if kind == "users" and token != self._user_token:
            return
        if kind == "devices" and token != self._device_token:
            return
        if kind == "profile" and token != self._profile_token:
            return
        self.failed.emit(kind, message)
