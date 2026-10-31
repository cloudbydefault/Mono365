"""Checkpoint B: Share generated TAPs via verified Teams 1:1 chat."""

from __future__ import annotations

from datetime import datetime, timezone

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from mono365.actions.ephemeral import EphemeralCredential
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.teams.discovery import TeamsDestinationDiscoveryResult, TeamsDestinationDiscoveryStatus
from mono365.teams.tap_message import preview_rows, shareable_tap_credentials
from mono365.teams.tap_cleanup import cleanup_retry_eligible
from mono365.teams.tap_cleanup_models import (
    TapMessageCleanupRecord,
    cleanup_status_display,
)
from mono365.teams.tap_cleanup_schedule import schedule_tap_message_cleanup
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
from mono365.teams.tap_validation import TapShareValidationError, validate_taps_for_teams_send
from mono365.teams.tap_sharing import TeamsTapShareSendResult
from mono365.teams.tap_sharing_policy import evaluate_tap_sharing_authorization
from mono365.ui.teams_tap_share_confirm_dialog import TeamsTapShareConfirmDialog
from mono365.ui.teams_tap_share_state import TapShareSendState, TeamsTapShareController
from mono365.ui.tap_cleanup_registration import TapCleanupRegistrationNotifier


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
        self.resize(820, 640)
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

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Share Temporary Access Pass values with a verified coworker in an existing "
            "one-to-one Microsoft Teams chat. Mono365 minimizes retained TAP references in "
            "this dialog, but Python cannot guarantee immediate erasure of every secret "
            "from process memory."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._policy = QLabel()
        self._policy.setWordWrap(True)
        self._policy.setObjectName("Muted")
        layout.addWidget(self._policy)

        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("Teams message format:"))
        self._format_selector = QComboBox()
        self._format_selector.addItems(
            (
                TapTeamsPresentationFormat.STANDARD_MESSAGE.confirmation_label(),
                TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD.confirmation_label(),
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

        self._preview_label = QLabel(
            f"TAP preview ({len(self._tap_credentials)} credential(s)):"
        )
        layout.addWidget(self._preview_label)
        self._preview = QTableWidget(len(self._tap_credentials), 4)
        self._preview.setHorizontalHeaderLabels(
            ("Name", "UPN", "TAP", "Expiration")
        )
        self._preview.verticalHeader().setVisible(False)
        self._preview.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._preview.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header = self._preview.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._preview.setColumnWidth(2, 160)
        self._refresh_preview_table()
        layout.addWidget(self._preview, 1)

        self._show_exact_check = QCheckBox(
            "Show exact TAP values in preview (required to review secrets before sending)"
        )
        self._show_exact_check.toggled.connect(self._toggle_exact_preview)
        layout.addWidget(self._show_exact_check)

        self._remove_after_expiry = QCheckBox(
            "Attempt to remove this Teams message after TAP expiration"
        )
        self._remove_after_expiry.setChecked(False)
        layout.addWidget(self._remove_after_expiry)

        cleanup_heading = QLabel("Message cleanup status")
        cleanup_heading.setObjectName("SectionHeading")
        layout.addWidget(cleanup_heading)
        self._cleanup_status = QLabel("Cleanup: Not scheduled")
        self._cleanup_status.setWordWrap(True)
        layout.addWidget(self._cleanup_status)
        self._cleanup_help = QLabel(
            "Mono365 performs scheduled message removal only while this application is "
            "running or after you reopen it. Delegated Chat.ReadWrite is required and is "
            "not requested during ordinary sign-in. Microsoft retention policies may "
            "preserve soft-deleted Teams messages for a period."
        )
        self._cleanup_help.setWordWrap(True)
        self._cleanup_help.setObjectName("Muted")
        layout.addWidget(self._cleanup_help)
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

        buttons = QHBoxLayout()
        self._synthetic_card_test = QPushButton("Send synthetic Adaptive Card test…")
        self._synthetic_card_test.clicked.connect(self._start_synthetic_card_test)
        self._verify_button = QPushButton("Verify coworker chat")
        self._verify_button.clicked.connect(self._start_verify)
        self._send_button = QPushButton("Send TAPs to Teams…")
        self._send_button.setObjectName("PrimaryAction")
        self._send_button.setEnabled(False)
        self._send_button.clicked.connect(self._start_send)
        buttons.addWidget(self._synthetic_card_test)
        buttons.addWidget(self._verify_button)
        buttons.addWidget(self._send_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self._close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._close_box.rejected.connect(self.reject)
        layout.addWidget(self._close_box)

        self._coworker_upn.textChanged.connect(self._on_inputs_changed)
        self._controller.discovery_completed.connect(self._on_discovery_completed)
        self._controller.send_completed.connect(self._on_send_completed)
        self._controller.synthetic_test_completed.connect(self._on_synthetic_test_completed)
        self._controller.operation_failed.connect(self._on_operation_failed)
        self._controller.send_state_changed.connect(self._on_send_state_changed)
        self._controller.cleanup_completed.connect(self._on_cleanup_completed)
        self._refresh_policy_text()
        self._sync_action_buttons()
        self._refresh_cleanup_ui()

    def _notify_cleanup_registered(self) -> None:
        notifier = self._cleanup_notifier
        if isinstance(notifier, TapCleanupRegistrationNotifier):
            notifier.notify_schedule_registered()

    def _on_format_changed(self, index: int) -> None:
        self._controller.set_presentation_format(
            TapTeamsPresentationFormat.from_combo_index(index)
        )

    def _start_synthetic_card_test(self) -> None:
        if (
            self._busy
            or self._controller.verified_destination is None
            or self._controller.send_state is TapShareSendState.SENDING
        ):
            return
        destination = self._controller.verified_destination
        operator = self._session.operator
        participants = destination.participant_summary(
            operator_display_name=operator.display_name if operator else None,
            operator_upn=operator.user_principal_name if operator else None,
        )
        confirm = QMessageBox.question(
            self,
            "Send synthetic Adaptive Card test",
            (
                "Send a clearly labeled synthetic TAP Adaptive Card to the verified "
                "Teams conversation?\n\n"
                f"Destination: {destination.display_label()}\n"
                f"{participants}\n\n"
                "No real generated TAP credentials are included."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm is not QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True, "Sending synthetic Adaptive Card test message…")
        try:
            self._controller.send_synthetic_adaptive_card_test()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _on_synthetic_test_completed(self, result: object) -> None:
        assert isinstance(result, TeamsTapShareSendResult)
        self._set_busy(False)
        message_id = result.graph_result.message_id or "—"
        self._status.setText(
            f"{result.delivery_note}\n"
            f"HTTP {result.graph_result.http_status} · message ID: {message_id}\n"
            "Inspect the Teams conversation to confirm card rendering."
        )
        self._sync_action_buttons()

    def _refresh_policy_text(self) -> None:
        status = evaluate_tap_sharing_authorization(self._session)
        self._policy.setText(status.summary)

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

    def _refresh_cleanup_ui(self) -> None:
        record = self._cleanup_record
        if record is None:
            self._cleanup_status.setText("Cleanup: Not scheduled")
            self._cleanup_retry.hide()
            return
        due_text = record.cleanup_due_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")
        self._cleanup_status.setText(
            f"Cleanup: {cleanup_status_display(record.status)}\n"
            f"Due (UTC): {record.cleanup_due_at.isoformat()}\n"
            f"Local due: {due_text}\n"
            f"Attempts: {record.attempt_count}"
        )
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
                "Coworker chat verified. Review every recipient, then send with explicit confirmation."
            )
            self._sync_action_buttons()
            return
        self._destination.setText("Destination: unavailable.")
        self._status.setText(result.detail)
        self._sync_action_buttons()

    def _on_send_completed(self, result: object) -> None:
        assert isinstance(result, TeamsTapShareSendResult)
        schedule_note = ""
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
                schedule_note = outcome.summary
                self._notify_cleanup_registered()
            else:
                schedule_note = outcome.summary
        self._set_busy(False)
        self._scrub_preview_secrets()
        self._tap_credentials = ()
        self._controller.release_retained_credentials()
        self._status.setText(
            f"{result.delivery_note}\n"
            f"HTTP {result.graph_result.http_status} · "
            f"TAPs delivered: {result.tap_count}\n"
            "Send is disabled for this bundle. Credential values are not shown again here."
            + (f"\n{schedule_note}" if schedule_note else "")
        )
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
        self._synthetic_card_test.setEnabled(
            not self._busy
            and state is TapShareSendState.READY
            and self._controller.verified_destination is not None
            and state is not TapShareSendState.SENDING
        )
        sending = state is TapShareSendState.SENDING
        self._coworker_upn.setEnabled(not self._busy and not terminal and not sending)
        self._format_selector.setEnabled(not self._busy and not terminal and not sending)
        self._show_exact_check.setEnabled(not terminal and not sending and not self._scrubbed)
        self._remove_after_expiry.setEnabled(
            not self._busy
            and not terminal
            and not sending
            and self._controller.send_state is not TapShareSendState.SENT
        )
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
