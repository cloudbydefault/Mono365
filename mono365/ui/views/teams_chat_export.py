"""Tools workflow: export Microsoft Teams chats for a verified user."""

from __future__ import annotations

import platform
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QDate, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QDateEdit,
)

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    export_configuration_fingerprint,
)
from mono365.graph.models import LiveUser
from mono365.teams.export.auth.client_credentials import TeamsExportProviderIdentity
from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.default_paths import suggested_teams_export_root
from mono365.teams.export.live_authorization import (
    LiveExportAuthorizationGrant,
    build_confirmed_snapshot,
)
from mono365.actions.audit import ActionAuditStore
from mono365.teams.export.models import (
    ExportDateRangeKind,
    ExportOutputFormat,
    TeamsExportAuthorization,
    TeamsExportDateSpec,
    TeamsExportRequest,
    VerifiedExportUser,
)
from mono365.teams.export.ui_formats import backend_formats_from_ui
from mono365.ui.assisted_user_resolution import format_assisted_user_candidate
from mono365.ui.graph_state import GraphStateController
from mono365.ui.live_user_picker import LiveUserPicker
from mono365.ui.teams_chat_export_review_dialog import TeamsChatExportReviewDialog
from mono365.ui.teams_chat_export_state import TeamsChatExportController, TeamsExportRunPayload
from mono365.ui.teams_export_client_secret_dialog import TeamsExportClientSecretDialog
from mono365.ui.widgets import PageHeader, StatusChip
from mono365.ui.tap_revoke_state import TapRevokeConfirmUserPayload, TapRevokeResolvePayload

_CANDIDATES_MAX_HEIGHT = 160

_DATE_CHOICES: tuple[tuple[str, ExportDateRangeKind], ...] = (
    ("Last 7 days", ExportDateRangeKind.LAST_7),
    ("Last 15 days", ExportDateRangeKind.LAST_15),
    ("Last 30 days", ExportDateRangeKind.LAST_30),
    ("Last 90 days", ExportDateRangeKind.LAST_90),
    ("Last 180 days", ExportDateRangeKind.LAST_180),
    ("Last 365 days", ExportDateRangeKind.LAST_365),
    ("Custom rolling days", ExportDateRangeKind.CUSTOM_DAYS),
    ("Custom start and end dates", ExportDateRangeKind.CUSTOM_DATES),
    ("All available history", ExportDateRangeKind.ALL),
)


class TeamsChatExportView(QWidget):
    back_requested = pyqtSignal()
    deployment_setup_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: TeamsChatExportController | None = None
        self._graph: GraphStateController | None = None
        self._deployment: DeploymentConfig | None = None
        self._export_config = TeamsExportDeploymentConfig()
        self._connected = False
        self._users_read = False
        self._tenant_id: str | None = None
        self._graph_generation: int | None = None
        self._operator_object_id: str | None = None
        self._verified_user: VerifiedExportUser | None = None
        self._output_root: Path | None = None
        self._grant: LiveExportAuthorizationGrant | None = None
        self._audit_store: ActionAuditStore | None = None
        self._search_generation = 0
        self._search_tenant_id = ""
        self._local_tz = datetime.now().astimezone().tzinfo
        self._tz_label = getattr(self._local_tz, "key", str(self._local_tz))
        self._readiness_live_ok = False
        self._readiness_known = False
        self._readiness_checking = False
        self._config_fingerprint = ""
        self._active_export_run_token: int | None = None

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        header = PageHeader(
            "Export Teams Chats",
            "Export a verified user's Teams conversations using the dedicated Chat.Read.All "
            "application. Mono365 never stores client secrets or conversation content in Activity History.",
            trailing=back,
        )

        self._stack = QStackedWidget()
        self._setup_page = QWidget()
        self._run_page = QWidget()
        self._result_page = QWidget()
        self._stack.addWidget(self._setup_page)
        self._stack.addWidget(self._run_page)
        self._stack.addWidget(self._result_page)
        self._build_setup_page()
        self._build_run_page()
        self._build_result_page()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(header)
        layout.addWidget(self._stack, 1)
        self._show_setup()
        self._sync_policy()

    def set_audit_store(self, store: ActionAuditStore) -> None:
        self._audit_store = store

    def bind_graph(self, graph: GraphStateController) -> None:
        if self._controller is not None:
            self._controller.deleteLater()
        self._graph = graph
        self._controller = TeamsChatExportController(graph.service)
        self._controller.search_completed.connect(self._on_search_completed)
        self._controller.search_failed.connect(self._set_status)
        self._controller.confirm_user_completed.connect(self._on_user_confirmed)
        self._controller.confirm_user_failed.connect(self._set_status)
        self._controller.resolve_completed.connect(self._on_user_resolved)
        self._controller.resolve_failed.connect(self._set_status)
        self._controller.readiness_completed.connect(self._on_readiness)
        self._controller.readiness_failed.connect(self._on_readiness_failed)
        self._controller.export_started.connect(self._on_export_started)
        self._controller.export_phase.connect(self._on_export_phase)
        self._controller.export_progress.connect(self._on_export_progress)
        self._controller.export_completed.connect(self._on_export_completed)
        self._controller.export_failed.connect(self._on_export_failed)
        self._user_picker.selection_changed.connect(self._on_picker_selection_changed)
        if self._output_root is None:
            self._output_root = suggested_teams_export_root()
            self._destination_label.setText(str(self._output_root))

    def set_deployment_context(
        self,
        deployment: DeploymentConfig | None,
        export_config: TeamsExportDeploymentConfig,
    ) -> None:
        fingerprint = (
            export_configuration_fingerprint(deployment, export_config)
            if deployment is not None
            else f"none:{int(export_config.enabled)}"
        )
        if (
            fingerprint == self._config_fingerprint
            and export_config == self._export_config
            and deployment is self._deployment
        ):
            return
        self._deployment = deployment
        self._export_config = export_config
        self._config_fingerprint = fingerprint
        self._readiness_live_ok = False
        self._readiness_known = False
        self._readiness_checking = False
        self._grant = None
        if self._controller is not None:
            self._controller.notify_runtime_configuration(deployment, export_config)
        self._sync_buttons()

    def refresh_readiness(self) -> None:
        if self._controller is None or self._readiness_checking:
            return
        self._readiness_checking = True
        self._readiness_known = False
        self._readiness_live_ok = False
        self._sync_buttons()
        try:
            self._controller.inspect_readiness(self._deployment, self._export_config)
        except ValueError as error:
            self._readiness_checking = False
            self._set_status(str(error))

    def set_graph_policy(
        self,
        *,
        connected: bool,
        users_read: bool,
        tenant_id: str | None,
        graph_generation: int | None,
        operator_object_id: str | None,
    ) -> None:
        changed = (
            connected != self._connected
            or users_read != self._users_read
            or tenant_id != self._tenant_id
            or graph_generation != self._graph_generation
            or operator_object_id != self._operator_object_id
        )
        self._connected = connected
        self._users_read = users_read
        self._tenant_id = tenant_id
        self._graph_generation = graph_generation
        self._operator_object_id = operator_object_id
        if changed:
            self._invalidate_user_selection()
            self._grant = None
            self._readiness_live_ok = False
            self._readiness_known = False
            self._active_export_run_token = None
            if self._controller is not None:
                self._controller.invalidate_export_operations(
                    reason="Graph session or operator changed."
                )
        self._sync_policy()
        self._sync_buttons()

    def invalidate_export_state(self) -> None:
        self._grant = None
        self._active_export_run_token = None
        if self._controller is not None:
            self._controller.invalidate_export_operations(reason="Export state invalidated.")
        if self._stack.currentWidget() is self._run_page:
            self._show_setup()

    def _build_setup_page(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(self._setup_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)
        content = QVBoxLayout(body)
        content.setContentsMargins(24, 16, 24, 24)
        content.setSpacing(12)

        self._policy = QLabel()
        self._policy.setObjectName("Muted")
        self._policy.setWordWrap(True)
        content.addWidget(self._policy)

        readiness_row = QHBoxLayout()
        self._chip_graph = StatusChip("Graph: —", tone="idle", max_width=180)
        self._chip_tenant = StatusChip("Tenant: —", tone="idle", max_width=200)
        self._chip_app = StatusChip("Export app: —", tone="idle", max_width=220)
        self._chip_perm = StatusChip("Chat.Read.All: —", tone="idle", max_width=220)
        readiness_row.addWidget(self._chip_graph)
        readiness_row.addWidget(self._chip_tenant)
        readiness_row.addWidget(self._chip_app)
        readiness_row.addWidget(self._chip_perm)
        readiness_row.addStretch()
        content.addLayout(readiness_row)

        self._readiness_detail = QLabel()
        self._readiness_detail.setWordWrap(True)
        self._readiness_detail.setObjectName("Muted")
        content.addWidget(self._readiness_detail)

        self._open_deployment = QPushButton("Open Advanced Deployment Setup…")
        self._open_deployment.setObjectName("SecondaryAction")
        self._open_deployment.clicked.connect(self.deployment_setup_requested.emit)
        content.addWidget(self._open_deployment)

        self._user_picker = LiveUserPicker("Target user")
        self._user_picker.resolve_requested.connect(self._start_resolve)
        self._user_picker.assisted_requested.connect(self._start_search)
        content.addWidget(self._user_picker)

        self._candidates = QListWidget()
        self._candidates.setMaximumHeight(_CANDIDATES_MAX_HEIGHT)
        self._candidates.hide()
        self._candidates.itemSelectionChanged.connect(self._on_candidate_selection_changed)
        content.addWidget(self._candidates)

        self._use_selected = QPushButton("Use selected user")
        self._use_selected.hide()
        self._use_selected.setEnabled(False)
        self._use_selected.clicked.connect(self._confirm_selected_user)
        content.addWidget(self._use_selected)

        identity_frame = QFrame()
        identity_frame.setObjectName("Panel")
        identity_form = QFormLayout(identity_frame)
        self._identity_name = QLabel("—")
        self._identity_upn = QLabel("—")
        self._identity_oid = QLabel("—")
        for label in (self._identity_name, self._identity_upn, self._identity_oid):
            label.setWordWrap(True)
            label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
        identity_form.addRow("Display name:", self._identity_name)
        identity_form.addRow("UPN:", self._identity_upn)
        identity_form.addRow("Object ID:", self._identity_oid)
        content.addWidget(identity_frame)

        date_frame = QFrame()
        date_frame.setObjectName("Panel")
        date_form = QFormLayout(date_frame)
        self._date_kind = QComboBox()
        for label, kind in _DATE_CHOICES:
            self._date_kind.addItem(label, kind)
        self._date_kind.setCurrentIndex(2)
        self._date_kind.currentIndexChanged.connect(self._on_date_controls_changed)
        date_form.addRow("Date range:", self._date_kind)

        self._custom_days = QSpinBox()
        self._custom_days.setRange(1, 3650)
        self._custom_days.setValue(30)
        self._custom_days.valueChanged.connect(self._on_date_controls_changed)
        self._custom_days_row = QLabel("Rolling days:")
        date_form.addRow(self._custom_days_row, self._custom_days)

        self._start_date = QDateEdit(calendarPopup=True)
        self._end_date = QDateEdit(calendarPopup=True)
        today = QDate.currentDate()
        self._start_date.setDate(today.addDays(-30))
        self._end_date.setDate(today)
        self._start_date.dateChanged.connect(self._on_date_controls_changed)
        self._end_date.dateChanged.connect(self._on_date_controls_changed)
        self._start_label = QLabel("Start (local):")
        self._end_label = QLabel("End (local):")
        date_form.addRow(self._start_label, self._start_date)
        date_form.addRow(self._end_label, self._end_date)

        self._tz_info = QLabel()
        self._window_preview = QLabel()
        self._window_preview.setWordWrap(True)
        self._all_history_warning = QLabel(
            "All-history exports can include very large volumes of confidential Teams data. "
            "Confirm scope with your organization before continuing."
        )
        self._all_history_warning.setObjectName("DangerText")
        self._all_history_warning.setWordWrap(True)
        self._all_history_warning.hide()
        date_form.addRow("Timezone:", self._tz_info)
        date_form.addRow("Effective window:", self._window_preview)
        date_form.addRow(self._all_history_warning)
        content.addWidget(date_frame)

        formats_frame = QFrame()
        formats_frame.setObjectName("Panel")
        formats_layout = QHBoxLayout(formats_frame)
        self._fmt_html = QCheckBox("HTML transcripts")
        self._fmt_csv = QCheckBox("CSV")
        self._fmt_json = QCheckBox("JSON")
        for box in (self._fmt_html, self._fmt_csv, self._fmt_json):
            box.setChecked(True)
            box.toggled.connect(self._sync_buttons)
        formats_layout.addWidget(self._fmt_html)
        formats_layout.addWidget(self._fmt_csv)
        formats_layout.addWidget(self._fmt_json)
        formats_layout.addStretch()
        content.addWidget(formats_frame)

        dest_row = QHBoxLayout()
        self._destination_label = QLabel()
        self._destination_label.setWordWrap(True)
        self._pick_destination = QPushButton("Choose folder…")
        self._pick_destination.clicked.connect(self._choose_destination)
        dest_row.addWidget(self._destination_label, 1)
        dest_row.addWidget(self._pick_destination)
        content.addLayout(dest_row)

        self._status = QLabel()
        self._status.setWordWrap(True)
        content.addWidget(self._status)

        self._review_button = QPushButton("Review and authorize…")
        self._review_button.clicked.connect(self._open_review)
        content.addWidget(self._review_button)
        content.addStretch()
        self._on_date_controls_changed()

    def _build_run_page(self) -> None:
        layout = QVBoxLayout(self._run_page)
        layout.setContentsMargins(24, 24, 24, 24)
        self._phase_label = QLabel("Preparing…")
        self._run_progress = QProgressBar()
        self._run_progress.setRange(0, 0)
        self._run_stats = QLabel()
        self._run_stats.setWordWrap(True)
        self._run_elapsed = QLabel("Elapsed: 0.0s")
        self._run_elapsed.setObjectName("Muted")
        self._cancel_button = QPushButton("Cancel export")
        self._cancel_button.clicked.connect(self._cancel_running)
        layout.addWidget(self._phase_label)
        layout.addWidget(self._run_progress)
        layout.addWidget(self._run_stats)
        layout.addWidget(self._run_elapsed)
        layout.addWidget(self._cancel_button)
        layout.addStretch()

    def _build_result_page(self) -> None:
        layout = QVBoxLayout(self._result_page)
        layout.setContentsMargins(24, 24, 24, 24)
        self._result_headline = QLabel()
        self._result_headline.setWordWrap(True)
        self._result_body = QLabel()
        self._result_body.setWordWrap(True)
        self._open_folder = QPushButton("Open export folder")
        self._open_html = QPushButton("Open HTML index")
        self._new_export = QPushButton("New export")
        self._open_folder.clicked.connect(self._open_export_folder)
        self._open_html.clicked.connect(self._open_html_index)
        self._new_export.clicked.connect(self._begin_new_export)
        row = QHBoxLayout()
        row.addWidget(self._open_folder)
        row.addWidget(self._open_html)
        row.addWidget(self._new_export)
        row.addStretch()
        layout.addWidget(self._result_headline)
        layout.addWidget(self._result_body)
        layout.addLayout(row)
        layout.addStretch()
        self._last_export_dir: Path | None = None
        self._last_html: Path | None = None

    def _show_setup(self) -> None:
        self._stack.setCurrentWidget(self._setup_page)

    def _show_running(self) -> None:
        self._stack.setCurrentWidget(self._run_page)

    def _show_results(self) -> None:
        self._stack.setCurrentWidget(self._result_page)

    def _sync_policy(self) -> None:
        if not self._connected:
            self._policy.setText(
                "Connect to Microsoft Graph with a delegated session to resolve users "
                "and authorize export."
            )
            self._chip_graph.setText("Graph: disconnected")
            self._chip_graph.set_tone("idle")
            return
        if not self._users_read:
            self._policy.setText(
                "User.Read.All (or equivalent user resolution access) is required for assisted "
                "target selection."
            )
        else:
            self._policy.setText(
                "Resolve and confirm a target user. Only verified resolution results can be exported."
            )
        self._chip_graph.setText("Graph: connected")
        self._chip_graph.set_tone("ok")
        self._tz_info.setText(self._tz_label)

    def _sync_buttons(self) -> None:
        busy = self._controller is not None and (
            self._controller.busy or self._controller.export_busy
        )
        live_allowed = self._live_export_allowed()
        has_user = self._verified_user is not None
        has_format = any(
            box.isChecked() for box in (self._fmt_html, self._fmt_csv, self._fmt_json)
        )
        has_dest = self._output_root is not None
        self._user_picker.set_busy(busy)
        self._review_button.setEnabled(
            live_allowed
            and self._readiness_known
            and not self._readiness_checking
            and self._export_config.enabled
            and self._connected
            and self._users_read
            and has_user
            and has_format
            and has_dest
            and not busy
        )
        self._pick_destination.setEnabled(not busy)

    def _live_export_allowed(self) -> bool:
        return self._readiness_live_ok and self._export_config.enabled

    def _on_readiness(self, payload: object) -> None:
        from mono365.ui.teams_chat_export_state import TeamsExportReadinessPayload

        if not isinstance(payload, TeamsExportReadinessPayload):
            return
        if payload.config_fingerprint != self._config_fingerprint:
            return
        self._readiness_checking = False
        self._readiness_known = True
        readiness = payload.readiness
        tenant = self._tenant_id or readiness.expected_tenant_id or "—"
        self._chip_tenant.setText(f"Tenant: {tenant[:20]}")
        self._chip_tenant.set_tone("ok" if readiness.tenant_matches else "warn")
        if self._export_config.enabled and readiness.export_client_id:
            self._chip_app.setText("Export app: configured")
            self._chip_app.set_tone("ok" if readiness.app_found else "warn")
        else:
            self._chip_app.setText("Export app: off")
            self._chip_app.set_tone("idle")
        self._readiness_live_ok = readiness.is_ready and self._export_config.enabled
        if not self._export_config.enabled:
            self._readiness_detail.setText(
                "Teams Chat Export is disabled. Enable it in Advanced Deployment Setup."
            )
        elif readiness.is_ready:
            self._chip_perm.setText("Chat.Read.All: ready")
            self._chip_perm.set_tone("ok")
            self._readiness_detail.setText(
                "Teams Chat Export is ready for live export. "
                f"{readiness.operator_message}"
            )
        else:
            self._chip_perm.setText("Chat.Read.All: blocked")
            self._chip_perm.set_tone("warn")
            lines = [readiness.operator_message, *readiness.details]
            self._readiness_detail.setText(" ".join(line for line in lines if line))
        self._sync_buttons()

    def _on_readiness_failed(self, message: str) -> None:
        self._readiness_checking = False
        self._readiness_known = False
        self._readiness_live_ok = False
        self._set_status(message)
        self._sync_buttons()

    def _on_export_started(self, run_token: int) -> None:
        self._active_export_run_token = run_token

    def _current_date_spec(self) -> TeamsExportDateSpec:
        kind = self._date_kind.currentData()
        if kind is ExportDateRangeKind.CUSTOM_DAYS:
            return TeamsExportDateSpec(
                kind=kind,
                custom_day_count=self._custom_days.value(),
            )
        if kind is ExportDateRangeKind.CUSTOM_DATES:
            start = self._start_date.date().toPyDate()
            end = self._end_date.date().toPyDate()
            return TeamsExportDateSpec(kind=kind, custom_start=start, custom_end=end)
        return TeamsExportDateSpec(kind=kind)

    def _on_date_controls_changed(self) -> None:
        kind = self._date_kind.currentData()
        self._custom_days_row.setVisible(kind is ExportDateRangeKind.CUSTOM_DAYS)
        self._custom_days.setVisible(kind is ExportDateRangeKind.CUSTOM_DAYS)
        custom_dates = kind is ExportDateRangeKind.CUSTOM_DATES
        self._start_label.setVisible(custom_dates)
        self._start_date.setVisible(custom_dates)
        self._end_label.setVisible(custom_dates)
        self._end_date.setVisible(custom_dates)
        self._all_history_warning.setVisible(kind is ExportDateRangeKind.ALL)
        try:
            preview = freeze_export_window(
                self._current_date_spec(),
                frozen_at=datetime.now(timezone.utc),
                local_tz=self._tz_label,
            )
            start = preview.created_start_utc
            end = preview.created_end_exclusive_utc
            if kind is ExportDateRangeKind.ALL:
                text = "All messages (no createdDateTime lower bound)."
            elif start and end:
                text = f"{start.isoformat()} → {end.isoformat()} (UTC bounds at review freeze)"
            else:
                text = "—"
            self._window_preview.setText(text)
        except Exception as error:
            self._window_preview.setText(str(error))
        self._grant = None

    def _choose_destination(self) -> None:
        start = str(self._output_root or suggested_teams_export_root())
        chosen = QFileDialog.getExistingDirectory(self, "Export destination", start)
        if not chosen:
            return
        self._output_root = Path(chosen)
        self._destination_label.setText(chosen)
        self._grant = None
        self._sync_buttons()

    def _invalidate_user_selection(self) -> None:
        self._verified_user = None
        self._identity_name.setText("—")
        self._identity_upn.setText("—")
        self._identity_oid.setText("—")
        self._candidates.clear()
        self._candidates.hide()
        self._use_selected.hide()
        self._user_picker.clear_selection()

    def _apply_verified_user(self, live: LiveUser) -> None:
        if self._tenant_id is None:
            return
        self._verified_user = TeamsChatExportController.verified_user_from_live(
            live,
            self._tenant_id,
        )
        self._identity_name.setText(live.display_name or "—")
        self._identity_upn.setText(self._verified_user.user_principal_name)
        self._identity_oid.setText(self._verified_user.object_id)
        self._grant = None
        self._sync_buttons()

    def _start_search(self) -> None:
        if self._controller is None:
            return
        try:
            self._controller.search_live_users(self._user_picker.input_text())
        except ValueError as error:
            self._set_status(str(error))

    def _start_resolve(self) -> None:
        if self._controller is None:
            return
        try:
            self._controller.resolve_direct(self._user_picker.input_text())
        except ValueError as error:
            self._set_status(str(error))

    def _on_search_completed(self, payload: object) -> None:
        from mono365.ui.tap_revoke_state import TapRevokeSearchPayload

        if not isinstance(payload, TapRevokeSearchPayload):
            return
        self._search_generation = payload.graph_generation
        self._search_tenant_id = payload.tenant_id
        self._candidates.clear()
        candidates = payload.result.candidates
        if not candidates:
            self._set_status("No matching users found.")
            self._candidates.hide()
            self._use_selected.hide()
            return
        for candidate in candidates:
            item = QListWidgetItem(format_assisted_user_candidate(candidate))
            item.setData(Qt.ItemDataRole.UserRole, candidate.object_id)
            self._candidates.addItem(item)
        self._candidates.show()
        self._use_selected.show()
        self._use_selected.setEnabled(False)

    def _on_candidate_selection_changed(self) -> None:
        self._use_selected.setEnabled(bool(self._candidates.selectedItems()))

    def _confirm_selected_user(self) -> None:
        items = self._candidates.selectedItems()
        if not items or self._controller is None:
            return
        object_id = str(items[0].data(Qt.ItemDataRole.UserRole))
        try:
            self._controller.confirm_selected_user(
                object_id,
                input_token=self._user_picker.input_text(),
                search_generation=self._search_generation,
                search_tenant_id=self._search_tenant_id,
            )
        except ValueError as error:
            self._set_status(str(error))

    def _on_user_confirmed(self, payload: object) -> None:
        if not isinstance(payload, TapRevokeConfirmUserPayload):
            return
        if payload.live is None:
            self._set_status(payload.message or "Could not confirm user.")
            return
        self._apply_verified_user(payload.live)
        self._candidates.hide()
        self._use_selected.hide()
        self._set_status("Target user verified.")

    def _on_user_resolved(self, payload: object) -> None:
        if not isinstance(payload, TapRevokeResolvePayload):
            return
        if payload.live is None:
            self._set_status(payload.message or "User could not be resolved.")
            return
        self._apply_verified_user(payload.live)
        self._set_status("Target user verified.")

    def _on_picker_selection_changed(self) -> None:
        self._sync_buttons()

    def _build_pending_request(self) -> TeamsExportRequest | None:
        if self._verified_user is None or self._output_root is None:
            return None
        try:
            formats = backend_formats_from_ui(
                include_html=self._fmt_html.isChecked(),
                include_csv=self._fmt_csv.isChecked(),
                include_json=self._fmt_json.isChecked(),
            )
        except ValueError as error:
            self._set_status(str(error))
            return None
        spec = self._current_date_spec()
        frozen = TeamsChatExportController.freeze_window_for_request(
            TeamsExportRequest(
                user=self._verified_user,
                authorization=TeamsExportAuthorization(
                    tenant_id=self._verified_user.tenant_id,
                    authorized=False,
                ),
                date_spec=spec,
                output_formats=formats,
                output_root=self._output_root,
            ),
            local_timezone=self._tz_label,
        )
        return TeamsExportRequest(
            user=self._verified_user,
            authorization=TeamsExportAuthorization(
                tenant_id=self._verified_user.tenant_id,
                authorized=False,
            ),
            date_spec=spec,
            output_formats=formats,
            output_root=self._output_root,
            frozen_window=frozen,
        )

    def _open_review(self) -> None:
        request = self._build_pending_request()
        if request is None or self._graph is None or self._deployment is None:
            self._set_status("Complete setup before review.")
            return
        session = self._graph.service.session
        if session is None or session.operator is None or self._graph_generation is None:
            self._set_status("Graph session is not available.")
            return
        export_client = self._export_config.application_client_id
        if not export_client:
            self._set_status("Teams Export application is not configured.")
            return
        provider = TeamsExportProviderIdentity(self._deployment.tenant_id, export_client)
        try:
            snapshot = build_confirmed_snapshot(
                request,
                deployment=self._deployment,
                export_config=self._export_config,
                session=session,
                session_generation=self._graph_generation,
                provider_identity=provider,
            )
        except Exception as error:
            self._set_status(str(error))
            return
        operator = session.operator
        body = (
            f"Operator: {operator.display_name} ({operator.user_principal_name})\n"
            f"Operator object ID: {operator.object_id}\n"
            f"Tenant: {session.tenant_id}\n\n"
            f"Target: {request.user.display_name} ({request.user.user_principal_name})\n"
            f"Target object ID: {request.user.object_id}\n\n"
            f"Frozen UTC window (at review):\n"
            f"  frozen_at: {request.frozen_window.frozen_at_utc.isoformat()}\n"
            f"  created_start: {request.frozen_window.created_start_utc}\n"
            f"  created_end_exclusive: {request.frozen_window.created_end_exclusive_utc}\n"
            f"  local timezone: {request.frozen_window.local_timezone}\n\n"
            f"Formats: {', '.join(sorted(f.value for f in request.output_formats))}\n"
            f"Destination root: {request.output_root}\n\n"
            "Application permission: Chat.Read.All (tenant-wide application access to Teams chats).\n"
            "Confidential Teams messages and metadata will be written to local files only."
        )
        dialog = TeamsChatExportReviewDialog(review_body=body, parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted or not dialog.confirmed:
            return
        secret_dialog = TeamsExportClientSecretDialog(parent=self)
        if secret_dialog.exec() != secret_dialog.DialogCode.Accepted:
            return
        secret = secret_dialog.client_secret
        if not secret:
            return
        self._grant = LiveExportAuthorizationGrant(snapshot=snapshot)
        self._show_running()
        self._phase_label.setText("Starting…")
        self._run_stats.setText("")
        assert self._controller is not None
        formats_label = ", ".join(sorted(f.value for f in request.output_formats))
        date_label = self._date_kind.currentText()
        self._controller.run_export(
            request=request,
            grant=self._grant,
            deployment=self._deployment,
            export_config=self._export_config,
            client_secret=secret,
            local_timezone=self._tz_label,
            audit_store=self._audit_store,
            formats_label=formats_label,
            date_scope_label=date_label,
        )

    def _on_export_phase(self, phase: str) -> None:
        self._phase_label.setText(phase)

    def _on_export_progress(self, update: object) -> None:
        from mono365.ui.teams_chat_export_state import TeamsExportProgressUpdate

        if not isinstance(update, TeamsExportProgressUpdate):
            return
        progress = update.progress
        skipped = (
            progress.messages_skipped_out_of_range
            + progress.messages_skipped_missing_timestamp
        )
        self._run_stats.setText(
            f"Pages: {progress.pages_fetched} | "
            f"Examined: {progress.messages_read} | "
            f"Selected: {progress.messages_kept} | "
            f"Skipped: {skipped}"
        )
        self._run_elapsed.setText(f"Elapsed: {update.elapsed_s:.1f}s")

    def _format_window_summary(self, window) -> str:
        if window is None:
            return "—"
        start = window.created_start_utc
        end = window.created_end_exclusive_utc
        if start and end:
            return f"{start.isoformat()} → {end.isoformat()} ({window.local_timezone})"
        if start:
            return f"From {start.isoformat()} ({window.local_timezone})"
        return f"All history (frozen {window.frozen_at_utc.isoformat()})"

    def _on_export_completed(self, payload: object) -> None:
        if not isinstance(payload, TeamsExportRunPayload):
            return
        if (
            self._active_export_run_token is not None
            and payload.run_token != self._active_export_run_token
        ):
            return
        result = payload.result
        self._grant = None
        from mono365.teams.export.models import TeamsExportStatus

        skipped = (
            result.progress.messages_skipped_out_of_range
            + result.progress.messages_skipped_missing_timestamp
        )
        window_line = self._format_window_summary(result.window)
        body_common = (
            f"User: {self._verified_user.user_principal_name if self._verified_user else '—'}\n"
            f"Date window: {window_line}\n"
            f"Scope label: {payload.date_scope_label}\n"
            f"Formats: {payload.formats_label}\n"
            f"Messages kept: {result.progress.messages_kept}\n"
            f"Messages skipped: {skipped}\n"
            f"Chats: {result.chat_count}\n"
            f"Elapsed: {payload.elapsed_s:.1f}s\n"
        )
        if result.status is TeamsExportStatus.COMPLETE and result.final_dir is not None:
            self._result_headline.setText("Export complete")
            extra = payload.audit_warning or ""
            self._result_body.setText(
                body_common + f"Location: {result.final_dir}\n{extra}".strip()
            )
            self._last_export_dir = result.final_dir
            index = result.final_dir / "index.html"
            self._last_html = index if index.is_file() else None
            self._open_html.setEnabled(self._last_html is not None)
            self._open_folder.setEnabled(True)
        elif result.status is TeamsExportStatus.CANCELLED:
            self._result_headline.setText("Export cancelled")
            residual = ""
            if result.staging_dir is not None:
                residual = f"\nResidual path: {result.staging_dir}"
            self._result_body.setText(
                body_common
                + (result.message or "The export was cancelled.")
                + residual
            )
            self._open_folder.setEnabled(result.final_dir is not None)
            self._open_html.setEnabled(False)
        elif result.status is TeamsExportStatus.FAILED or result.status is TeamsExportStatus.PARTIAL:
            self._result_headline.setText(
                "Export failed" if result.status is TeamsExportStatus.FAILED else "Export incomplete"
            )
            residual = ""
            if result.staging_dir is not None:
                residual = f"\nResidual sensitive files may remain under: {result.staging_dir}"
            self._result_body.setText(
                body_common + (result.message or "The export did not complete.") + residual
            )
            self._open_folder.setEnabled(bool(result.final_dir or result.staging_dir))
            self._open_html.setEnabled(False)
        else:
            self._result_headline.setText("Export did not complete successfully")
            self._result_body.setText(body_common + (result.message or ""))
            self._open_html.setEnabled(False)
            self._open_folder.setEnabled(result.final_dir is not None)
        self._last_export_dir = result.final_dir or result.staging_dir
        self._show_results()

    def _on_export_failed(self, message: str) -> None:
        self._grant = None
        self._result_headline.setText("Export failed")
        self._result_body.setText(message)
        self._open_folder.setEnabled(False)
        self._open_html.setEnabled(False)
        self._show_results()

    def _cancel_running(self) -> None:
        if self._controller is not None:
            self._controller.cancel_export()

    def _open_export_folder(self) -> None:
        if self._last_export_dir is None:
            return
        path = str(self._last_export_dir)
        if platform.system() == "Darwin":
            subprocess.run(["open", path], check=False)
        elif platform.system() == "Windows":
            subprocess.run(["explorer", path], check=False)

    def _open_html_index(self) -> None:
        if self._last_html is None:
            return
        path = str(self._last_html)
        if platform.system() == "Darwin":
            subprocess.run(["open", path], check=False)
        elif platform.system() == "Windows":
            subprocess.run(["start", "", path], shell=True, check=False)

    def _begin_new_export(self) -> None:
        self._grant = None
        self._show_setup()

    def _set_status(self, message: str) -> None:
        self._status.setText(message)
        self._sync_buttons()