"""Checkpoint B: Share generated TAPs via verified Teams 1:1 chat."""

from __future__ import annotations

from datetime import datetime, timezone

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.ephemeral import EphemeralCredential
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.teams.discovery import TeamsDestinationDiscoveryResult, TeamsDestinationDiscoveryStatus
from mono365.teams.tap_message import preview_rows, shareable_tap_credentials
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
)
from mono365.teams.tap_cleanup import cleanup_retry_eligible
from mono365.teams.tap_cleanup_models import (
    TapCleanupStatus,
    TapMessageCleanupRecord,
    cleanup_status_display,
)
from mono365.teams.tap_cleanup_schedule import schedule_tap_message_cleanup
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
from mono365.teams.tap_validation import TapShareValidationError, validate_taps_for_teams_send
from mono365.teams.tap_sharing import TeamsTapShareSendResult
from mono365.teams.tap_sharing_policy import (
    TapSharingAuthorizationSource,
    evaluate_tap_sharing_authorization,
)
from mono365.ui.teams_tap_share_confirm_dialog import TeamsTapShareConfirmDialog
from mono365.ui.teams_tap_share_state import TapShareSendState, TeamsTapShareController
from mono365.ui.tap_cleanup_registration import TapCleanupRegistrationNotifier

_INTRO_TEXT = (
    "Send Temporary Access Passes to a verified coworker in Microsoft Teams."
)
_CLEANUP_TECHNICAL_HELP = (
    "Mono365 performs scheduled message removal only while this application is "
    "running or after you reopen it. Delegated Chat.ReadWrite is required and is "
    "not requested during ordinary sign-in. Microsoft retention policies may "
    "preserve soft-deleted Teams messages for a period."
)
_TECHNICAL_DETAILS_MAX_HEIGHT = 120


class TeamsTapShareDialog(QDialog):
    def __init__(
        self,
        credentials: tuple[EphemeralCredential, ...],
        service: GraphSessionService,
        session: GraphSession,
        *,
        parent=None,
        cleanup_store: TapMessageCleanupStore | None = None,
        cleanup_notifier: object | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Share via Teams")
        self.setMinimumSize(520, 420)
        self.resize(720, 560)
        self._session = session
        self._tap_credentials = shareable_tap_credentials(credentials)
        self._busy = False
        self._show_exact = False
        self._scrubbed = False
        self._cleanup_store = cleanup_store or default_tap_cleanup_store()
        self._cleanup_notifier = cleanup_notifier
        self._cleanup_record: TapMessageCleanupRecord | None = None
        self._controller = TeamsTapShareController(
            service,
            self._tap_credentials,
            cleanup_store=self._cleanup_store,
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 10)
        outer.setSpacing(8)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(8)

        intro = QLabel(_INTRO_TEXT)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._auth_readiness = QLabel()
        self._auth_readiness.setWordWrap(True)
        self._auth_readiness.setObjectName("Muted")
        layout.addWidget(self._auth_readiness)

        self._auth_failure = QLabel()
        self._auth_failure.setWordWrap(True)
        layout.addWidget(self._auth_failure)

        self._policy_details_toggle = QPushButton("Technical details")
        self._policy_details_toggle.setCheckable(True)
        self._policy_details_toggle.setFlat(True)
        self._policy_details_toggle.toggled.connect(self._toggle_policy_details)
        layout.addWidget(self._policy_details_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        self._policy_details = QPlainTextEdit()
        self._policy_details.setReadOnly(True)
        self._policy_details.setMaximumHeight(_TECHNICAL_DETAILS_MAX_HEIGHT)
        self._policy_details.hide()
        layout.addWidget(self._policy_details)

        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("Teams message format:"))
        self._format_selector = QComboBox()
        self._format_selector.addItems(
            (
                TapTeamsPresentationFormat.STANDARD_MESSAGE.confirmation_label(),
                TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD.confirmation_label(),
                TapTeamsPresentationFormat.NATIVE_GRAPH_HTML.confirmation_label(),
                TapTeamsPresentationFormat.HYBRID_ADAPTIVE_CARD_COPY.confirmation_label(),
            )
        )
        self._format_selector.setCurrentIndex(0)
        self._format_selector.currentIndexChanged.connect(self._on_format_changed)
        format_row.addWidget(self._format_selector, stretch=1)
        layout.addLayout(format_row)

        upn_row = QHBoxLayout()
        upn_row.addWidget(QLabel("Coworker UPN:"))
        self._coworker_upn = QLineEdit()
        self._coworker_upn.setPlaceholderText("colleague@contoso.com")
        upn_row.addWidget(self._coworker_upn, stretch=1)
        layout.addLayout(upn_row)

        self._destination = QLabel("Destination: not verified yet.")
        self._destination.setWordWrap(True)
        layout.addWidget(self._destination)

        self._send_state_label = QLabel("Send state: Not verified")
        self._send_state_label.setWordWrap(True)
        layout.addWidget(self._send_state_label)

        self._preview_section = QWidget()
        preview_layout = QVBoxLayout(self._preview_section)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)
        self._preview_label = QLabel(
            f"TAP preview ({len(self._tap_credentials)} credential(s)):"
        )
        preview_layout.addWidget(self._preview_label)
        self._preview = QTableWidget(len(self._tap_credentials), 4)
        self._preview.setHorizontalHeaderLabels(
            ("Name", "UPN", "TAP", "Expiration")
        )
        self._preview.verticalHeader().setVisible(False)
        self._preview.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._preview.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._preview.setMinimumHeight(120)
        self._refresh_preview_table()
        attach_table_column_layout(
            self._preview,
            settings_key="dialogs.teams_tap_share.preview",
            columns=(
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(default_width=180),
                TableColumnSpec(
                    kind=ColumnResizeKind.FIXED,
                    default_width=160,
                    minimum_width=160,
                ),
                TableColumnSpec(default_width=140),
            ),
        )
        preview_layout.addWidget(self._preview)
        self._show_exact_check = QCheckBox(
            "Show exact TAP values in preview (required to review secrets before sending)"
        )
        self._show_exact_check.toggled.connect(self._toggle_exact_preview)
        preview_layout.addWidget(self._show_exact_check)
        self._remove_after_expiry = QCheckBox(
            "Attempt to remove this Teams message after TAP expiration"
        )
        self._remove_after_expiry.setChecked(False)
        preview_layout.addWidget(self._remove_after_expiry)
        layout.addWidget(self._preview_section)

        self._success_receipt = QLabel()
        self._success_receipt.setWordWrap(True)
        self._success_receipt.hide()
        layout.addWidget(self._success_receipt)

        cleanup_heading = QLabel("Message cleanup")
        cleanup_heading.setObjectName("SectionHeading")
        layout.addWidget(cleanup_heading)
        self._cleanup_status = QLabel("Cleanup not scheduled")
        self._cleanup_status.setWordWrap(True)
        layout.addWidget(self._cleanup_status)

        self._cleanup_details_toggle = QPushButton("Technical details")
        self._cleanup_details_toggle.setCheckable(True)
        self._cleanup_details_toggle.setFlat(True)
        self._cleanup_details_toggle.toggled.connect(self._toggle_cleanup_details)
        layout.addWidget(self._cleanup_details_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        self._cleanup_details = QPlainTextEdit()
        self._cleanup_details.setReadOnly(True)
        self._cleanup_details.setPlainText(_CLEANUP_TECHNICAL_HELP)
        self._cleanup_details.setMaximumHeight(_TECHNICAL_DETAILS_MAX_HEIGHT)
        self._cleanup_details.hide()
        layout.addWidget(self._cleanup_details)

        self._cleanup_retry = QPushButton("Retry cleanup")
        self._cleanup_retry.clicked.connect(self._retry_cleanup)
        self._cleanup_retry.hide()
        layout.addWidget(self._cleanup_retry)

        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.hide()
        layout.addWidget(self._progress)

        layout.addStretch(1)
        self._scroll.setWidget(content)
        outer.addWidget(self._scroll, stretch=1)

        footer = QFrame()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(0, 4, 0, 0)
        footer_layout.setSpacing(8)
        buttons = QHBoxLayout()
        self._verify_button = QPushButton("Verify coworker chat")
        self._verify_button.clicked.connect(self._start_verify)
        self._send_button = QPushButton("Send TAPs to Teams…")
        self._send_button.setObjectName("PrimaryAction")
        self._send_button.setEnabled(False)
        self._send_button.clicked.connect(self._start_send)
        buttons.addWidget(self._verify_button)
        buttons.addWidget(self._send_button)
        buttons.addStretch(1)
        footer_layout.addLayout(buttons)
        self._close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._close_box.rejected.connect(self.reject)
        footer_layout.addWidget(self._close_box)
        outer.addWidget(footer)

        self._coworker_upn.textChanged.connect(self._on_inputs_changed)
        self._controller.discovery_completed.connect(self._on_discovery_completed)
        self._controller.send_completed.connect(self._on_send_completed)
        self._controller.operation_failed.connect(self._on_operation_failed)
        self._controller.send_state_changed.connect(self._on_send_state_changed)
        self._controller.cleanup_completed.connect(self._on_cleanup_completed)
        self._refresh_policy_text()
        self._sync_action_buttons()
        self._refresh_cleanup_ui()

    def _toggle_policy_details(self, visible: bool) -> None:
        self._policy_details.setVisible(visible)

    def _toggle_cleanup_details(self, visible: bool) -> None:
        self._cleanup_details.setVisible(visible)

    def _notify_cleanup_registered(self) -> None:
        notifier = self._cleanup_notifier
        if isinstance(notifier, TapCleanupRegistrationNotifier):
            notifier.notify_schedule_registered()

    def _on_format_changed(self, index: int) -> None:
        self._controller.set_presentation_format(
            TapTeamsPresentationFormat.from_combo_index(index)
        )

    def _authorization_headline(self, status) -> str:
        if status.configuration_read_failed:
            return (
                "Real TAP sharing is unavailable because local authorization settings "
                "could not be read safely."
            )
        if status.explicit_revocation:
            return (
                "Real TAP sharing is disabled in Settings for this tenant and operator."
            )
        if not status.authorized_for_real_send:
            return (
                "Real TAP sharing is disabled. Enable it in Settings → Teams integration "
                "for this tenant and signed-in operator."
            )
        return status.summary.split(". ", maxsplit=1)[0] + "."

    def _refresh_policy_text(self) -> None:
        status = evaluate_tap_sharing_authorization(self._session)
        self._policy_details.setPlainText(status.summary)
        if status.authorized_for_real_send:
            if status.authorization_source is TapSharingAuthorizationSource.PERSISTENT:
                readiness = "Teams TAP sharing enabled for this tenant."
            else:
                readiness = (
                    "Teams TAP sharing enabled for this tenant (legacy environment "
                    "variables)."
                )
            self._auth_readiness.setText(
                f"{readiness}\n"
                "Local readiness does not replace organizational approval."
            )
            self._auth_readiness.show()
            self._auth_failure.hide()
            self._policy_details_toggle.hide()
            self._policy_details.hide()
            self._policy_details_toggle.setChecked(False)
            return
        self._auth_readiness.hide()
        self._auth_failure.setText(self._authorization_headline(status))
        self._auth_failure.show()
        self._policy_details_toggle.show()

    def _send_state_display(self, state: TapShareSendState) -> str:
        labels = {
            TapShareSendState.NOT_VERIFIED: "Not verified",
            TapShareSendState.READY: "Ready",
            TapShareSendState.SENDING: "Sending",
            TapShareSendState.SENT: "Sent",
            TapShareSendState.FAILED: "Failed",
            TapShareSendState.DELIVERY_UNCERTAIN: "Delivery uncertain",
        }
        return labels[state]

    def _on_send_state_changed(self, state: object) -> None:
        assert isinstance(state, TapShareSendState)
        self._send_state_label.setText(f"Send state: {self._send_state_display(state)}")
        self._sync_action_buttons()

    @staticmethod
    def _format_cleanup_compact(record: TapMessageCleanupRecord) -> str:
        local_due = record.cleanup_due_at.astimezone()
        stamp = local_due.strftime("%d %b %H:%M %Z")
        status = record.status
        if status is TapCleanupStatus.COMPLETED:
            return "Cleanup completed · soft-delete accepted"
        if status is TapCleanupStatus.SCHEDULED:
            return f"Cleanup scheduled · {stamp}"
        if status is TapCleanupStatus.DUE:
            return f"Cleanup due · {stamp}"
        if status is TapCleanupStatus.PENDING_AUTHORIZATION:
            return f"Cleanup pending authorization · {stamp}"
        if status is TapCleanupStatus.FAILED:
            return f"Cleanup failed · {stamp}"
        if status is TapCleanupStatus.UNCERTAIN:
            return f"Cleanup uncertain · {stamp}"
        if status is TapCleanupStatus.IN_PROGRESS:
            return f"Cleanup in progress · {stamp}"
        raise ValueError(f"Unsupported cleanup status: {status!r}")

    def _cleanup_technical_details(self, record: TapMessageCleanupRecord | None) -> str:
        lines = [_CLEANUP_TECHNICAL_HELP, ""]
        if record is None:
            return "\n".join(lines).strip()
        lines.extend(
            (
                f"Status: {cleanup_status_display(record.status)}",
                f"Due (UTC): {record.cleanup_due_at.astimezone(timezone.utc).isoformat()}",
                f"Local due: {record.cleanup_due_at.astimezone().strftime('%Y-%m-%d %H:%M %Z')}",
                f"Attempts: {record.attempt_count}",
                f"Message ID: {record.message_id}",
            )
        )
        if record.last_error_category.value != "none":
            lines.append(f"Last error: {record.last_error_category.value}")
        return "\n".join(lines)

    def _refresh_cleanup_ui(self) -> None:
        record = self._cleanup_record
        if record is None:
            self._cleanup_status.setText("Cleanup not scheduled")
            self._cleanup_details.setPlainText(_CLEANUP_TECHNICAL_HELP)
            self._cleanup_retry.hide()
            return
        self._cleanup_status.setText(self._format_cleanup_compact(record))
        self._cleanup_details.setPlainText(self._cleanup_technical_details(record))
        if cleanup_retry_eligible(record, now=datetime.now(timezone.utc)):
            self._cleanup_retry.show()
            self._cleanup_retry.setEnabled(not self._busy)
        else:
            self._cleanup_retry.hide()

    def _retry_cleanup(self) -> None:
        record = self._cleanup_record
        if record is None or not cleanup_retry_eligible(
            record,
            now=datetime.now(timezone.utc),
        ) or self._busy:
            return
        self._set_busy(True, "Retrying Teams message cleanup…")
        self._controller.retry_message_cleanup(record)

    def _on_cleanup_completed(self, record: object) -> None:
        assert isinstance(record, TapMessageCleanupRecord)
        self._cleanup_record = record
        self._set_busy(False)
        self._refresh_cleanup_ui()
        if record.status.value in {"failed", "uncertain"}:
            self._status.setText(
                f"Cleanup {cleanup_status_display(record.status).lower()}. "
                "Use Retry cleanup or inspect Technical details."
            )

    def _refresh_preview_table(self) -> None:
        if not self._tap_credentials:
            return
        rows = preview_rows(self._tap_credentials)
        for row_index, row in enumerate(rows):
            self._preview.setItem(row_index, 0, QTableWidgetItem(row.target_display_name))
            upn_item = QTableWidgetItem(row.target_upn)
            upn_item.setToolTip(row.target_upn)
            self._preview.setItem(row_index, 1, upn_item)
            tap_text = (
                self._tap_credentials[row_index].secret_value
                if self._show_exact
                else row.masked_tap
            )
            self._preview.setItem(row_index, 2, QTableWidgetItem(tap_text))
            detail_parts: list[str] = []
            if row.expiration_text != "—":
                detail_parts.append(row.expiration_text)
            if row.one_time_text != "—":
                detail_parts.append(f"One-time use: {row.one_time_text}")
            detail = " · ".join(detail_parts) if detail_parts else "—"
            detail_item = QTableWidgetItem(detail)
            detail_item.setToolTip(detail)
            self._preview.setItem(row_index, 3, detail_item)

    def _toggle_exact_preview(self, checked: bool) -> None:
        if checked and self._controller.send_state is TapShareSendState.SENT:
            self._show_exact_check.setChecked(False)
            return
        self._show_exact = checked
        self._refresh_preview_table()

    def _set_preview_section_visible(self, visible: bool) -> None:
        self._preview_section.setVisible(visible)

    def _success_receipt_text(self, result: TeamsTapShareSendResult) -> str:
        recipient = (
            result.destination.peer_user_principal_name
            or result.destination.display_label()
        )
        format_label = self._controller.presentation_format.confirmation_label()
        tap_label = "1 TAP" if result.tap_count == 1 else f"{result.tap_count} TAPs"
        return (
            f"Message accepted · HTTP {result.graph_result.http_status} · {tap_label}\n"
            f"{format_label} · {recipient}\n"
            "HTTP acceptance means the message was queued for delivery, not that "
            "the recipient has read it."
        )

    def _on_inputs_changed(self, *_args) -> None:
        if self._busy or self._controller.send_state in (
            TapShareSendState.SENT,
            TapShareSendState.DELIVERY_UNCERTAIN,
        ):
            return
        self._controller.invalidate_verification()
        self._destination.setText("Destination: not verified yet.")
        self._sync_action_buttons()

    def _start_verify(self) -> None:
        if self._busy or self._controller.send_state is TapShareSendState.SENT:
            return
        upn = self._coworker_upn.text().strip()
        if not upn:
            self._status.setText("Enter the coworker's exact user principal name.")
            return
        context = self._controller.begin_discovery(coworker_upn=upn)
        self._destination.setText("Destination: verifying…")
        self._sync_action_buttons()
        self._set_busy(True, "Verifying coworker identity and one-to-one Teams chat…")
        self._controller.discover_coworker_chat(context=context)

    def _start_send(self) -> None:
        if (
            self._busy
            or self._controller.verified_destination is None
            or self._controller.send_state is TapShareSendState.SENT
            or self._controller.send_state is TapShareSendState.SENDING
        ):
            return
        status = evaluate_tap_sharing_authorization(self._session)
        if not status.authorized_for_real_send:
            QMessageBox.warning(
                self,
                "Real TAP sharing disabled",
                status.summary,
            )
            return
        try:
            validate_taps_for_teams_send(self._tap_credentials)
        except TapShareValidationError as error:
            self._status.setText(str(error))
            return
        destination = self._controller.verified_destination
        operator = self._session.operator
        participants = destination.participant_summary(
            operator_display_name=operator.display_name if operator else None,
            operator_upn=operator.user_principal_name if operator else None,
        )
        if not TeamsTapShareConfirmDialog.confirm(
            parent=self,
            destination_label=destination.display_label(),
            participant_summary=participants,
            credentials=self._tap_credentials,
            reveal_exact_taps=self._show_exact,
            presentation_format=self._controller.presentation_format,
        ):
            return
        self._set_busy(True, "Sending TAPs to the verified Teams conversation…")
        try:
            self._controller.send_taps()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _on_discovery_completed(self, result: object) -> None:
        assert isinstance(result, TeamsDestinationDiscoveryResult)
        self._set_busy(False)
        if (
            result.status is TeamsDestinationDiscoveryStatus.FOUND
            and result.destination is not None
            and self._controller.verified_destination is not None
        ):
            self._destination.setText(
                f"Destination: {result.destination.display_label()}\n{result.detail}"
            )
            self._status.setText(
                "Coworker chat verified. Review recipients, then send with confirmation."
            )
            self._sync_action_buttons()
            return
        self._destination.setText("Destination: unavailable.")
        self._status.setText(result.detail)
        self._sync_action_buttons()

    def _on_send_completed(self, result: object) -> None:
        assert isinstance(result, TeamsTapShareSendResult)
        cleanup_warning = ""
        if self._remove_after_expiry.isChecked():
            destination = result.destination
            outcome = schedule_tap_message_cleanup(
                store=self._cleanup_store,
                session=self._session,
                destination=destination,
                send_result=result,
                credentials=self._tap_credentials,
            )
            if outcome.promised and outcome.record is not None:
                self._cleanup_record = outcome.record
                self._notify_cleanup_registered()
            elif outcome.summary:
                cleanup_warning = outcome.summary
        self._set_busy(False)
        self._scrub_preview_secrets()
        self._tap_credentials = ()
        self._controller.release_retained_credentials()
        self._success_receipt.setText(self._success_receipt_text(result))
        self._success_receipt.show()
        self._set_preview_section_visible(False)
        self._status.setText(cleanup_warning)
        self._remove_after_expiry.setEnabled(False)
        self._refresh_cleanup_ui()
        self._sync_action_buttons()

    def _on_operation_failed(self, message: str) -> None:
        self._set_busy(False)
        state = self._controller.send_state
        if state is TapShareSendState.DELIVERY_UNCERTAIN:
            self._status.setText(
                f"{message}\n"
                "Do not automatically resend. Inspect the Teams conversation before "
                "attempting anything else."
            )
            self._send_button.setEnabled(False)
        else:
            if state is not TapShareSendState.SENT:
                self._destination.setText("Destination: unavailable.")
            self._status.setText(message)
        self._sync_action_buttons()

    def _sync_action_buttons(self) -> None:
        state = self._controller.send_state
        auth = evaluate_tap_sharing_authorization(self._session).authorized_for_real_send
        terminal = state in {
            TapShareSendState.SENT,
            TapShareSendState.DELIVERY_UNCERTAIN,
        }
        self._verify_button.setEnabled(
            not self._busy and not terminal and state is not TapShareSendState.SENDING
        )
        can_send = (
            not self._busy
            and state is TapShareSendState.READY
            and self._controller.verified_destination is not None
            and auth
        )
        self._send_button.setEnabled(can_send)
        sending = state is TapShareSendState.SENDING
        self._coworker_upn.setEnabled(not self._busy and not terminal and not sending)
        self._format_selector.setEnabled(not self._busy and not terminal and not sending)
        preview_editable = (
            not terminal
            and not sending
            and not self._scrubbed
            and state is not TapShareSendState.SENT
        )
        self._show_exact_check.setEnabled(preview_editable)
        self._remove_after_expiry.setEnabled(
            not self._busy
            and not terminal
            and not sending
            and state is not TapShareSendState.SENT
        )
        if state is TapShareSendState.SENT:
            self._set_preview_section_visible(False)
        close_enabled = not sending
        self._close_box.button(QDialogButtonBox.StandardButton.Close).setEnabled(close_enabled)

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        self._busy = busy
        self._sync_action_buttons()
        if busy:
            self._progress.show()
            if message:
                self._status.setText(message)
        else:
            self._progress.hide()

    def _scrub_preview_secrets(self) -> None:
        if self._scrubbed:
            return
        self._show_exact = False
        self._show_exact_check.setChecked(False)
        rows = preview_rows(self._tap_credentials)
        for row_index, row in enumerate(rows):
            tap_item = self._preview.item(row_index, 2)
            if tap_item is not None:
                tap_item.setText(row.masked_tap)
        self._scrubbed = True

    def reject(self) -> None:
        if self._controller.send_state is TapShareSendState.SENDING:
            QMessageBox.warning(
                self,
                "Send in progress",
                "A Teams send is still in progress. Wait for completion before closing "
                "this dialog.",
            )
            return
        self._controller.mark_ui_closed()
        self._scrub_preview_secrets()
        if self._controller.send_state is not TapShareSendState.SENT:
            if self._controller.send_state is not TapShareSendState.DELIVERY_UNCERTAIN:
                self._controller.invalidate_verification()
        super().reject()

    def closeEvent(self, event) -> None:
        if self._controller.send_state is TapShareSendState.SENDING:
            event.ignore()
            QMessageBox.warning(
                self,
                "Send in progress",
                "A Teams send is still in progress. Wait for completion before closing "
                "this dialog.",
            )
            return
        super().closeEvent(event)
