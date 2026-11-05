"""PyQt6 timer-driven TAP cleanup while deployment Graph is connected."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from PyQt6.QtCore import QObject, QThreadPool, QTimer, Qt, pyqtSignal

from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.graph.session import GraphSessionService
from mono365.teams.tap_cleanup_claim import reconcile_orphaned_in_progress_claims
from mono365.teams.tap_cleanup_runner import run_due_tap_message_cleanups
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store
from mono365.teams.tap_cleanup_timing import next_cleanup_wake_at, timer_delay_ms
from mono365.teams.tap_cleanup import reconcile_cleanup_records
from mono365.ui.teams_integration_state import _TeamsWorker

logger = logging.getLogger(__name__)

_MIN_TIMER_DELAY_MS = 50


class TapCleanupScheduler(QObject):
    """Schedule and run TAP cleanups without blocking the GUI thread."""

    records_changed = pyqtSignal()

    def __init__(
        self,
        service: GraphSessionService,
        *,
        store: TapMessageCleanupStore | None = None,
        thread_pool: QThreadPool | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._store = store or default_tap_cleanup_store()
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timer)
        self._workers: set[_TeamsWorker] = set()
        self._run_active = False
        self._armed = False

    def handle_connection(self, connection: GraphConnection) -> None:
        connected = connection.state in {
            GraphConnectionState.CONNECTED,
            GraphConnectionState.PERMISSION_LIMITED,
        }
        if (
            not connected
            or connection.auth_mode is not GraphAuthMode.DEPLOYMENT
            or connection.session is None
        ):
            self.stop()
            return
        self._armed = True
        now = datetime.now(timezone.utc)
        try:
            reconcile_cleanup_records(self._store, now=now)
            reconcile_orphaned_in_progress_claims(self._store, now=now)
        except RuntimeError:
            logger.warning("TAP cleanup reconciliation failed", exc_info=True)
        self._start_background_run()
        self._arm_timer()

    def stop(self) -> None:
        self._armed = False
        self._timer.stop()

    def on_schedule_registered(self) -> None:
        """Recalculate the next wake time after a new cleanup record is saved."""

        if not self._armed:
            return
        self.records_changed.emit()
        self._arm_timer()

    def _arm_timer(self) -> None:
        if not self._armed:
            self._timer.stop()
            return
        if self._run_active:
            self._timer.stop()
            return
        session = self._service.session
        if session is None:
            self._timer.stop()
            return
        now = datetime.now(timezone.utc)
        try:
            records = self._store.load_records()
        except RuntimeError:
            self._timer.stop()
            return
        wake_at = next_cleanup_wake_at(records, session=session, now=now)
        if wake_at is None:
            self._timer.stop()
            return
        delay = timer_delay_ms(wake_at=wake_at, now=now)
        if delay <= 0:
            self._timer.stop()
            if self._armed and not self._run_active:
                self._start_background_run()
            return
        self._timer.start(max(delay, _MIN_TIMER_DELAY_MS))

    def _start_background_run(self) -> None:
        if self._run_active or not self._armed:
            return
        session = self._service.session
        auth = getattr(self._service, "_auth", None)
        if session is None or auth is None:
            return
        self._run_active = True
        self._timer.stop()
        generation = self._service.generation

        def run() -> int:
            if not self._armed:
                return 0
            if generation != self._service.generation:
                logger.debug(
                    "Skipping queued TAP cleanup pass for stale session generation %s",
                    generation,
                )
                return 0
            return run_due_tap_message_cleanups(
                session=session,
                auth=auth,
                store=self._store,
            )

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(
            self._run_completed,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._run_failed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._workers.add(worker)
        self._pool.start(worker)

    def _run_completed(self, worker: _TeamsWorker, _value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._run_active = False
        if not self._armed:
            self._timer.stop()
            return
        if generation != self._service.generation:
            logger.debug(
                "Ignoring TAP cleanup pass completion for stale session generation %s",
                generation,
            )
            self._arm_timer()
            return
        self.records_changed.emit()
        self._arm_timer()

    def _run_failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        self._run_active = False
        if not self._armed:
            self._timer.stop()
            return
        if generation != self._service.generation:
            logger.debug(
                "Ignoring TAP cleanup pass failure for stale session generation %s",
                generation,
            )
            self._arm_timer()
            return
        logger.warning("Background TAP cleanup pass failed: %s", message)
        self._arm_timer()

    def _on_timer(self) -> None:
        if not self._armed:
            return
        if self._run_active:
            return
        self._start_background_run()
