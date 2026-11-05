"""Persistent Teams TAP message cleanup management (Settings)."""

from __future__ import annotations

from datetime import datetime, timezone

from PyQt6.QtCore import QObject, QThreadPool, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphAuthError
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
)
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup, cleanup_retry_eligible
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord, cleanup_status_display
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store
from mono365.ui.teams_integration_state import _TeamsWorker


class TapCleanupManagementController(QObject):
    records_loaded = pyqtSignal(object)
    operation_failed = pyqtSignal(str)
    permission_checked = pyqtSignal(str)

    def __init__(
        self,
        service: GraphSessionService,
        *,
        store: TapMessageCleanupStore | None = None,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._store = store or default_tap_cleanup_store()
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._workers: set[_TeamsWorker] = set()

    def refresh_records(self) -> None:
        try:
            records = self._store.load_records()
        except RuntimeError as error:
            self.operation_failed.emit(str(error))
            return
        self.records_loaded.emit(records)

    def retry_record(self, record_id: str) -> None:
        session = self._require_session()
        auth = self._require_auth()
        generation = self._service.generation
        now = datetime.now(timezone.utc)

        def run() -> TapMessageCleanupRecord:
            stored = self._store.get(record_id)
            if stored is None:
                raise ValueError("This cleanup record is no longer available.")
            if not cleanup_retry_eligible(stored, now=now):
                raise ValueError(
                    "This cleanup record is not eligible for retry yet."
                )
            return attempt_tap_message_cleanup(
                store=self._store,
                session=session,
                auth=auth,
                record=stored,
                now=now,
            )

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._retry_done)
        worker.signals.failed.connect(self._worker_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def probe_cleanup_permission(self) -> None:
        auth = self._require_auth()
        generation = self._service.generation

        def run() -> str:
            granted = auth.probe_capabilities(
                frozenset({GraphCapability.TEAMS_CHAT_READWRITE})
            )
            if GraphCapability.TEAMS_CHAT_READWRITE in granted:
                return "Chat.ReadWrite is available silently for cleanup."
            return (
                "Chat.ReadWrite is not available silently. Use Request permission "
                "when your tenant allows additional consent."
            )

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._permission_done)
        worker.signals.failed.connect(self._worker_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def request_cleanup_permission(self) -> None:
        auth = self._require_auth()
        generation = self._service.generation

        def run() -> str:
            request = getattr(auth, "request_capabilities_interactive", None)
            if request is None:
                raise ValueError(
                    "Interactive permission requests are unavailable for this sign-in mode."
                )
            try:
                request(frozenset({GraphCapability.TEAMS_CHAT_READWRITE}))
            except GraphAuthError as error:
                raise ValueError(str(error)) from error
            return "Permission request completed. Check cleanup permission again."

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._permission_done)
        worker.signals.failed.connect(self._worker_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    @pyqtSlot(object, object, int)
    def _retry_done(self, worker: _TeamsWorker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            return
        self.refresh_records()

    @pyqtSlot(object, object, int)
    def _permission_done(self, worker: _TeamsWorker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            return
        assert isinstance(value, str)
        self.permission_checked.emit(value)

    @pyqtSlot(object, str, int)
    def _worker_failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            return
        self.operation_failed.emit(message)

    def _require_session(self) -> GraphSession:
        session = self._service.session
        if session is None:
            raise ValueError("Sign in to Microsoft Graph before managing cleanup records.")
        return session

    def _require_auth(self) -> GraphTokenProvider:
        auth = getattr(self._service, "_auth", None)
        if auth is None:
            raise ValueError("Deployment Graph sign-in is required.")
        return auth


class TeamsTapCleanupPanel(QFrame):
    """Non-secret list of scheduled TAP message cleanups."""

    def __init__(self, controller: TapCleanupManagementController, *, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._controller = controller
        self._records: tuple[TapMessageCleanupRecord, ...] = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(8)
        title = QLabel("TEAMS TAP MESSAGE CLEANUP")
        title.setObjectName("PanelTitle")
        layout.addWidget(title)
        intro = QLabel(
            "Review scheduled soft-delete tasks for Teams messages sent with optional "
            "expiration cleanup. Mono365 runs cleanup while this application is open. "
            "No TAP values or message bodies are stored here."
        )
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        layout.addWidget(intro)
        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ("Status", "Due (UTC)", "Chat", "Message", "Attempts")
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        attach_table_column_layout(
            self._table,
            settings_key="panels.teams_tap_cleanup.table",
            columns=(
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=72),
                TableColumnSpec(default_width=140),
                TableColumnSpec(default_width=160),
                TableColumnSpec(default_width=160),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=80),
            ),
        )
        layout.addWidget(self._table)
        self._table.itemSelectionChanged.connect(self._update_retry_enabled)
        self._feedback = QLabel()
        self._feedback.setWordWrap(True)
        self._feedback.setObjectName("Muted")
        layout.addWidget(self._feedback)
        actions = QHBoxLayout()
        actions.addStretch()
        self._refresh_button = QPushButton("Refresh")
        self._retry_button = QPushButton("Retry selected")
        self._probe_button = QPushButton("Check cleanup permission")
        self._request_button = QPushButton("Request Chat.ReadWrite…")
        actions.addWidget(self._refresh_button)
        actions.addWidget(self._retry_button)
        actions.addWidget(self._probe_button)
        actions.addWidget(self._request_button)
        layout.addLayout(actions)
        self._refresh_button.clicked.connect(controller.refresh_records)
        self._retry_button.clicked.connect(self._retry_selected)
        self._probe_button.clicked.connect(controller.probe_cleanup_permission)
        self._request_button.clicked.connect(controller.request_cleanup_permission)
        controller.records_loaded.connect(self._apply_records)
        controller.operation_failed.connect(self._show_error)
        controller.permission_checked.connect(self._show_feedback)

    def set_graph_connected(self, connected: bool) -> None:
        enabled = connected
        self._refresh_button.setEnabled(enabled)
        self._retry_button.setEnabled(enabled and self._selected_retry_eligible())
        self._probe_button.setEnabled(enabled)
        self._request_button.setEnabled(enabled)

    def _retry_selected(self) -> None:
        row = self._table.currentRow()
        if row < 0 or row >= len(self._records):
            self._show_error("Select a cleanup record to retry.")
            return
        record = self._records[row]
        self._controller.retry_record(record.record_id)

    def _selected_retry_eligible(self) -> bool:
        row = self._table.currentRow()
        if row < 0 or row >= len(self._records):
            return False
        return cleanup_retry_eligible(self._records[row])

    def _apply_records(self, records: object) -> None:
        assert isinstance(records, tuple)
        self._records = records
        self._table.setRowCount(len(records))
        for index, record in enumerate(records):
            assert isinstance(record, TapMessageCleanupRecord)
            self._table.setItem(
                index,
                0,
                QTableWidgetItem(cleanup_status_display(record.status)),
            )
            self._table.setItem(
                index,
                1,
                QTableWidgetItem(record.cleanup_due_at.astimezone(timezone.utc).isoformat()),
            )
            self._table.setItem(index, 2, QTableWidgetItem(_truncate(record.chat_id)))
            self._table.setItem(index, 3, QTableWidgetItem(_truncate(record.message_id)))
            self._table.setItem(
                index,
                4,
                QTableWidgetItem(str(record.attempt_count)),
            )
        self._feedback.setText(f"{len(records)} cleanup record(s) loaded.")
        self._retry_button.setEnabled(self._selected_retry_eligible())

    def _update_retry_enabled(self) -> None:
        self._retry_button.setEnabled(self._selected_retry_eligible())

    def _show_error(self, message: str) -> None:
        self._feedback.setText(message)

    def _show_feedback(self, message: str) -> None:
        self._feedback.setText(message)


def _truncate(value: str, limit: int = 28) -> str:
    if len(value) <= limit:
        return value
    return f"{value[: limit - 1]}…"
