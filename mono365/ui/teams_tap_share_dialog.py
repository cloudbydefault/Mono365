"""Checkpoint B: Share generated TAPs via verified Teams 1:1 chat."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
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
from mono365.teams.tap_message import format_tap_teams_message, preview_rows, shareable_tap_credentials
from mono365.teams.tap_sharing import TeamsTapShareSendResult
from mono365.teams.tap_sharing_policy import real_tap_teams_transmission_allowed
from mono365.ui.teams_tap_share_state import TeamsTapShareController


class TeamsTapShareDialog(QDialog):
    def __init__(
        self,
        credentials: tuple[EphemeralCredential, ...],
        service: GraphSessionService,
        session: GraphSession,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Share via Teams")
        self.resize(820, 640)
        self._session = session
        self._tap_credentials = shareable_tap_credentials(credentials)
        self._controller = TeamsTapShareController(service, self._tap_credentials)
        self._busy = False
        self._show_exact = False

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Share Temporary Access Pass values with a verified coworker in an existing "
            "one-to-one Microsoft Teams chat. Mono365 does not store TAP values after "
            "this dialog closes."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._policy = QLabel()
        self._policy.setWordWrap(True)
        self._policy.setObjectName("Muted")
        layout.addWidget(self._policy)

        upn_row = QHBoxLayout()
        upn_row.addWidget(QLabel("Coworker UPN:"))
        self._coworker_upn = QLineEdit()
        self._coworker_upn.setPlaceholderText("colleague@contoso.com")
        upn_row.addWidget(self._coworker_upn, stretch=1)
        layout.addLayout(upn_row)

        self._destination = QLabel("Destination: not verified yet.")
        self._destination.setWordWrap(True)
        layout.addWidget(self._destination)

        self._preview_label = QLabel(
            f"TAP preview ({len(self._tap_credentials)} credential(s)):"
        )
        layout.addWidget(self._preview_label)
        self._preview = QTableWidget(len(self._tap_credentials), 4)
        self._preview.setHorizontalHeaderLabels(
            ("Name", "UPN", "TAP", "Expiration / one-time")
        )
        self._preview.verticalHeader().setVisible(False)
        self._refresh_preview_table()
        layout.addWidget(self._preview, 1)

        self._show_exact_check = QCheckBox("Show exact TAP values in preview before sending")
        self._show_exact_check.toggled.connect(self._toggle_exact_preview)
        layout.addWidget(self._show_exact_check)

        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.hide()
        layout.addWidget(self._progress)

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
        layout.addLayout(buttons)

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.reject)
        layout.addWidget(close_box)

        self._coworker_upn.textChanged.connect(self._on_inputs_changed)
        self._controller.discovery_completed.connect(self._on_discovery_completed)
        self._controller.send_completed.connect(self._on_send_completed)
        self._controller.operation_failed.connect(self._on_operation_failed)
        self._refresh_policy_text()

    def _refresh_policy_text(self) -> None:
        if real_tap_teams_transmission_allowed():
            self._policy.setText(
                "Real TAP transmission: authorized for this environment "
                "(MONO365_TEAMS_TAP_SHARING_APPROVED=1)."
            )
        else:
            self._policy.setText(
                "Real TAP transmission: disabled by default. Full preview and verification "
                "are available, but sending real TAP values requires organizational "
                "security approval (environment authorization only — not a Settings toggle)."
            )

    def _refresh_preview_table(self) -> None:
        rows = preview_rows(self._tap_credentials)
        for row_index, row in enumerate(rows):
            self._preview.setItem(row_index, 0, QTableWidgetItem(row.target_display_name))
            self._preview.setItem(row_index, 1, QTableWidgetItem(row.target_upn))
            tap_text = (
                self._tap_credentials[row_index].secret_value
                if self._show_exact
                else row.masked_tap
            )
            self._preview.setItem(row_index, 2, QTableWidgetItem(tap_text))
            detail = row.expiration_text
            if row.one_time_text != "—":
                detail = f"{detail} · One-time: {row.one_time_text}"
            self._preview.setItem(row_index, 3, QTableWidgetItem(detail))

    def _toggle_exact_preview(self, checked: bool) -> None:
        self._show_exact = checked
        self._refresh_preview_table()

    def _on_inputs_changed(self, *_args) -> None:
        if self._busy:
            return
        self._controller.invalidate_verification()
        self._destination.setText("Destination: not verified yet.")
        self._send_button.setEnabled(False)

    def _start_verify(self) -> None:
        if self._busy:
            return
        upn = self._coworker_upn.text().strip()
        if not upn:
            self._status.setText("Enter the coworker's exact user principal name.")
            return
        context = self._controller.begin_discovery(coworker_upn=upn)
        self._destination.setText("Destination: verifying…")
        self._send_button.setEnabled(False)
        self._set_busy(True, "Verifying coworker identity and one-to-one Teams chat…")
        self._controller.discover_coworker_chat(context=context)

    def _start_send(self) -> None:
        if self._busy or self._controller.verified_destination is None:
            return
        if self._controller.send_in_flight:
            return
        destination = self._controller.verified_destination
        operator = self._session.operator
        participants = destination.participant_summary(
            operator_display_name=operator.display_name if operator else None,
            operator_upn=operator.user_principal_name if operator else None,
        )
        if not real_tap_teams_transmission_allowed():
            QMessageBox.warning(
                self,
                "Real TAP sharing disabled",
                "Real Temporary Access Pass transmission via Teams is not enabled for "
                "this environment. Request organizational security approval before "
                "setting MONO365_TEAMS_TAP_SHARING_APPROVED=1 for authorized testing.",
            )
            return
        preview = format_tap_teams_message(self._tap_credentials)
        confirm = QMessageBox(self)
        confirm.setIcon(QMessageBox.Icon.Warning)
        confirm.setWindowTitle("Confirm Teams TAP sharing")
        confirm.setText(
            f"Send {len(self._tap_credentials)} Temporary Access Pass(es) to Teams?"
        )
        confirm.setInformativeText(
            f"Destination: {destination.display_label()}\n"
            f"{participants}\n\n"
            "The message will include exact TAP values. Recipients must treat it as "
            "confidential.\n\n"
            f"Message preview:\n{preview[:1200]}"
            + ("…" if len(preview) > 1200 else "")
        )
        confirm.setStandardButtons(
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Ok
        )
        confirm.button(QMessageBox.StandardButton.Ok).setText("Send TAPs to Teams")
        if confirm.exec() != QMessageBox.StandardButton.Ok:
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
                "Coworker chat verified. Review the preview, then send with explicit confirmation."
            )
            self._send_button.setEnabled(
                not self._controller.send_in_flight
                and real_tap_teams_transmission_allowed()
            )
            return
        self._destination.setText("Destination: unavailable.")
        self._status.setText(result.detail)
        self._send_button.setEnabled(False)

    def _on_send_completed(self, result: object) -> None:
        assert isinstance(result, TeamsTapShareSendResult)
        self._set_busy(False)
        self._status.setText(
            f"{result.delivery_note}\n"
            f"HTTP {result.graph_result.http_status} · "
            f"TAPs sent: {result.tap_count}"
        )

    def _on_operation_failed(self, message: str) -> None:
        self._set_busy(False)
        self._destination.setText("Destination: unavailable.")
        if "Delivery uncertain" in message or "delivery uncertain" in message.casefold():
            self._status.setText(message)
        else:
            self._status.setText(message)
        self._send_button.setEnabled(False)

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        self._busy = busy
        self._verify_button.setEnabled(not busy)
        can_send = (
            not busy
            and not self._controller.send_in_flight
            and self._controller.verified_destination is not None
            and real_tap_teams_transmission_allowed()
        )
        self._send_button.setEnabled(can_send)
        self._coworker_upn.setEnabled(not busy)
        if busy:
            self._progress.show()
            if message:
                self._status.setText(message)
        else:
            self._progress.hide()

    def reject(self) -> None:
        self._controller.invalidate_verification()
        super().reject()
