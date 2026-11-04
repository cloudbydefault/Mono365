"""Checkpoint A dialog: Teams discovery and dummy test message."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from mono365.graph.capabilities import (
    GraphCapability,
    optional_teams_cleanup_graph_scopes,
    optional_teams_graph_scopes,
    scope_for,
)
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestinationKind
from mono365.teams.discovery import (
    TeamsDestinationDiscoveryResult,
    TeamsDestinationDiscoveryStatus,
    TeamsDiscoveryDiagnostic,
)
from mono365.teams.integration import TeamsCheckpointSendResult
from mono365.teams.messaging import CHECKPOINT_A_TEST_MESSAGE
from mono365.teams.tap_sharing import TeamsTapShareSendResult
from mono365.ui.teams_card_test_confirm_dialog import TeamsCardTestConfirmDialog
from mono365.ui.teams_integration_state import (
    TeamsDiscoveryMode,
    TeamsIntegrationController,
)


class TeamsIntegrationTestDialog(QDialog):
    def __init__(
        self,
        controller: TeamsIntegrationController,
        session: GraphSession,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teams integration test")
        self.resize(760, 620)
        self._controller = controller
        self._session = session
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(
            "Checkpoint A sends a harmless test message to a verified Microsoft "
            "Teams destination (self-chat or an existing one-to-one test user chat). "
            "For a verified one-to-one test user chat, you can send synthetic Teams "
            "experiments (Adaptive Card layout or native Graph HTML TAP message) without "
            "generating a real TAP."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._permissions = QLabel()
        self._permissions.setWordWrap(True)
        self._permissions.setObjectName("Muted")
        layout.addWidget(self._permissions)

        self._operator = QLabel()
        self._operator.setWordWrap(True)
        layout.addWidget(self._operator)

        destination_heading = QLabel("Destination mode")
        layout.addWidget(destination_heading)
        mode_row = QHBoxLayout()
        self._mode_group = QButtonGroup(self)
        self._self_mode = QRadioButton("My Teams chat (self-chat)")
        self._test_user_mode = QRadioButton("One verified test user (1:1 chat)")
        self._self_mode.setChecked(True)
        self._mode_group.addButton(self._self_mode)
        self._mode_group.addButton(self._test_user_mode)
        mode_row.addWidget(self._self_mode)
        mode_row.addWidget(self._test_user_mode)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        test_user_row = QHBoxLayout()
        test_user_row.addWidget(QLabel("Test user UPN:"))
        self._test_user_upn = QLineEdit()
        self._test_user_upn.setPlaceholderText("colleague@contoso.com")
        self._test_user_upn.setEnabled(False)
        test_user_row.addWidget(self._test_user_upn, stretch=1)
        layout.addLayout(test_user_row)
        self._test_user_mode.toggled.connect(self._on_test_user_mode_toggled)
        self._self_mode.toggled.connect(self._on_verification_inputs_changed)
        self._test_user_mode.toggled.connect(self._on_verification_inputs_changed)
        self._test_user_upn.textChanged.connect(self._on_verification_inputs_changed)

        self._destination = QLabel("Destination: not verified yet.")
        self._destination.setWordWrap(True)
        layout.addWidget(self._destination)

        self._preview = QLabel()
        self._preview.setWordWrap(True)
        self._preview.setObjectName("Muted")
        self._preview.setText(f"Test message preview:\n{CHECKPOINT_A_TEST_MESSAGE}")
        layout.addWidget(self._preview)

        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.hide()
        layout.addWidget(self._progress)

        buttons_row = QHBoxLayout()
        self._discover_button = QPushButton("Verify destination")
        self._discover_button.clicked.connect(self._start_discovery)
        self._synthetic_card_test = QPushButton("Send synthetic Adaptive Card test…")
        self._synthetic_card_test.setEnabled(False)
        self._synthetic_card_test.clicked.connect(self._start_synthetic_card_test)
        self._synthetic_codeblock_test = QPushButton(
            "Send synthetic native TAP message test…"
        )
        self._synthetic_codeblock_test.setEnabled(False)
        self._synthetic_codeblock_test.clicked.connect(self._start_synthetic_codeblock_test)
        self._synthetic_hybrid_test = QPushButton(
            "Send synthetic hybrid card + Copy test…"
        )
        self._synthetic_hybrid_test.setEnabled(False)
        self._synthetic_hybrid_test.clicked.connect(self._start_synthetic_hybrid_test)
        self._synthetic_hybrid_two_test = QPushButton(
            "Send synthetic hybrid two-account test…"
        )
        self._synthetic_hybrid_two_test.setEnabled(False)
        self._synthetic_hybrid_two_test.clicked.connect(
            self._start_synthetic_hybrid_two_account_test
        )
        self._send_button = QPushButton("Send test message…")
        self._send_button.setObjectName("PrimaryAction")
        self._send_button.setEnabled(False)
        self._send_button.clicked.connect(self._start_send)
        buttons_row.addWidget(self._discover_button)
        buttons_row.addWidget(self._synthetic_card_test)
        buttons_row.addWidget(self._synthetic_codeblock_test)
        buttons_row.addWidget(self._synthetic_hybrid_test)
        buttons_row.addWidget(self._synthetic_hybrid_two_test)
        buttons_row.addWidget(self._send_button)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.reject)
        layout.addWidget(close_box)

        controller.discovery_completed.connect(self._on_discovery_completed)
        controller.send_completed.connect(self._on_send_completed)
        controller.synthetic_card_test_completed.connect(
            self._on_synthetic_card_test_completed
        )
        controller.operation_failed.connect(self._on_operation_failed)

        self._refresh_static_fields()

    def _refresh_static_fields(self) -> None:
        granted = self._session.granted_capabilities
        send = GraphCapability.TEAMS_CHAT_MESSAGE_SEND in granted
        read = GraphCapability.TEAMS_CHAT_READ_BASIC in granted
        users_read = GraphCapability.USERS_READ in granted
        optional = optional_teams_graph_scopes()
        cleanup = optional_teams_cleanup_graph_scopes()
        self._permissions.setText(
            "Optional Teams permissions (not part of default deployment registration):\n"
            f"· {scope_for(GraphCapability.TEAMS_CHAT_MESSAGE_SEND)} "
            f"{'granted' if send else 'missing'} — send chat messages\n"
            f"· {scope_for(GraphCapability.TEAMS_CHAT_READ_BASIC)} "
            f"{'granted' if read else 'missing'} — list chats for verification\n"
            f"· {scope_for(GraphCapability.USERS_READ)} "
            f"{'granted' if users_read else 'missing'} — resolve test user UPN\n"
            f"Optional cleanup (Checkpoint C, separate approval): {', '.join(cleanup) or '—'}\n"
            f"Required for this test: {', '.join(optional)}"
        )
        operator = self._session.operator
        if operator is not None:
            self._operator.setText(
                "Signed-in operator: "
                f"{operator.display_name or '—'} · "
                f"{operator.user_principal_name or '—'}\n"
                f"Tenant: {self._session.tenant_id}"
            )
        else:
            self._operator.setText(f"Tenant: {self._session.tenant_id}")

    def _on_test_user_mode_toggled(self, enabled: bool) -> None:
        self._test_user_upn.setEnabled(enabled and not self._busy)

    def _on_verification_inputs_changed(self, *_args) -> None:
        if self._busy:
            return
        self._controller.invalidate_verification()
        self._destination.setText("Destination: not verified yet.")
        self._send_button.setEnabled(False)
        self._synthetic_card_test.setEnabled(False)
        self._synthetic_codeblock_test.setEnabled(False)
        self._synthetic_hybrid_test.setEnabled(False)
        self._synthetic_hybrid_two_test.setEnabled(False)

    def _synthetic_card_destination_ready(self) -> bool:
        destination = self._controller.verified_destination
        return (
            destination is not None
            and destination.kind is TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE
        )

    def _sync_send_buttons(self) -> None:
        can_send = (
            not self._busy
            and not self._controller.send_in_flight
            and self._controller.verified_destination is not None
        )
        self._send_button.setEnabled(can_send)
        self._synthetic_card_test.setEnabled(
            can_send and self._synthetic_card_destination_ready()
        )
        self._synthetic_codeblock_test.setEnabled(
            can_send and self._synthetic_card_destination_ready()
        )
        self._synthetic_hybrid_test.setEnabled(
            can_send and self._synthetic_card_destination_ready()
        )
        self._synthetic_hybrid_two_test.setEnabled(
            can_send and self._synthetic_card_destination_ready()
        )

    def _start_discovery(self) -> None:
        if self._busy:
            return
        if self._test_user_mode.isChecked():
            mode = TeamsDiscoveryMode.TEST_USER_ONE_TO_ONE
            upn = self._test_user_upn.text()
        else:
            mode = TeamsDiscoveryMode.OPERATOR_SELF_CHAT
            upn = ""
        context = self._controller.begin_discovery(mode=mode, test_user_upn=upn)
        self._destination.setText("Destination: verifying…")
        self._send_button.setEnabled(False)
        self._synthetic_card_test.setEnabled(False)
        self._synthetic_codeblock_test.setEnabled(False)
        self._synthetic_hybrid_test.setEnabled(False)
        self._synthetic_hybrid_two_test.setEnabled(False)
        if mode is TeamsDiscoveryMode.TEST_USER_ONE_TO_ONE:
            self._set_busy(
                True,
                "Resolving test user and searching for a verified one-to-one chat…",
            )
            try:
                self._controller.discover_test_user_chat(
                    context=context,
                    test_user_upn=upn,
                )
            except ValueError as error:
                self._set_busy(False)
                self._destination.setText("Destination: unavailable.")
                self._send_button.setEnabled(False)
                self._status.setText(str(error))
            return
        self._set_busy(True, "Discovering a verified self-chat via Microsoft Graph…")
        self._controller.discover_self_chat(context=context)

    def _start_synthetic_card_test(self) -> None:
        if (
            self._busy
            or not self._synthetic_card_destination_ready()
            or self._controller.send_in_flight
        ):
            return
        destination = self._controller.verified_destination
        assert destination is not None
        if not TeamsCardTestConfirmDialog.confirm(
            parent=self,
            session=self._session,
            destination=destination,
        ):
            return
        self._set_busy(True, "Sending synthetic Adaptive Card test message…")
        try:
            self._controller.send_synthetic_adaptive_card_test()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _start_synthetic_codeblock_test(self) -> None:
        if (
            self._busy
            or not self._synthetic_card_destination_ready()
            or self._controller.send_in_flight
        ):
            return
        destination = self._controller.verified_destination
        assert destination is not None
        if not TeamsCardTestConfirmDialog.confirm(
            parent=self,
            session=self._session,
            destination=destination,
            test_kind="graph_codeblock",
        ):
            return
        self._set_busy(True, "Sending synthetic Graph HTML codeblock test message…")
        try:
            self._controller.send_synthetic_graph_codeblock_test()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _start_synthetic_hybrid_test(self) -> None:
        if (
            self._busy
            or not self._synthetic_card_destination_ready()
            or self._controller.send_in_flight
        ):
            return
        destination = self._controller.verified_destination
        assert destination is not None
        if not TeamsCardTestConfirmDialog.confirm(
            parent=self,
            session=self._session,
            destination=destination,
            test_kind="hybrid_card_copy",
        ):
            return
        self._set_busy(True, "Sending synthetic hybrid card + Copy test message…")
        try:
            self._controller.send_synthetic_hybrid_card_copy_test()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _start_synthetic_hybrid_two_account_test(self) -> None:
        if (
            self._busy
            or not self._synthetic_card_destination_ready()
            or self._controller.send_in_flight
        ):
            return
        destination = self._controller.verified_destination
        assert destination is not None
        if not TeamsCardTestConfirmDialog.confirm(
            parent=self,
            session=self._session,
            destination=destination,
            test_kind="hybrid_two_account",
        ):
            return
        self._set_busy(True, "Sending synthetic hybrid two-account test message…")
        try:
            self._controller.send_synthetic_hybrid_two_account_test()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _start_send(self) -> None:
        if self._busy or self._controller.verified_destination is None:
            return
        if self._controller.send_in_flight:
            return
        destination = self._controller.verified_destination
        operator = self._session.operator
        participant_text = destination.participant_summary(
            operator_display_name=operator.display_name if operator else None,
            operator_upn=operator.user_principal_name if operator else None,
        )
        confirm = QMessageBox(self)
        confirm.setIcon(QMessageBox.Icon.Warning)
        confirm.setWindowTitle("Confirm Teams test message")
        confirm.setText(
            "Send the Checkpoint A dummy message to the verified destination?"
        )
        confirm.setInformativeText(
            f"Destination: {destination.display_label()}\n"
            f"{participant_text}\n\n"
            f"Message:\n{CHECKPOINT_A_TEST_MESSAGE}"
        )
        confirm.setStandardButtons(
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Ok
        )
        confirm.button(QMessageBox.StandardButton.Ok).setText("Send test message")
        if confirm.exec() != QMessageBox.StandardButton.Ok:
            return
        self._set_busy(True, "Sending test message to verified destination…")
        try:
            self._controller.send_test_message()
        except ValueError as error:
            self._set_busy(False)
            self._status.setText(str(error))

    def _on_discovery_completed(self, result: object) -> None:
        assert isinstance(result, TeamsDestinationDiscoveryResult)
        self._set_busy(False)
        diagnostic_line = _diagnostic_label(result.diagnostic)
        stats = (
            f"Chats examined: {result.chats_examined}"
            if result.chats_examined
            else "Chats examined: 0"
        )
        if result.one_on_one_candidates:
            stats += f" · One-on-one candidates: {result.one_on_one_candidates}"
        if result.status is TeamsDestinationDiscoveryStatus.FOUND and result.destination:
            if self._controller.verified_destination is None:
                self._destination.setText("Destination: unavailable.")
                self._status.setText(
                    "Verification result was ignored because the destination inputs changed."
                )
                self._send_button.setEnabled(False)
                self._synthetic_card_test.setEnabled(False)
                return
            self._destination.setText(
                f"Destination: {result.destination.display_label()}\n"
                f"{result.detail}\n{stats}"
            )
            extra = ""
            if self._synthetic_card_destination_ready():
                extra = (
                    " You can send synthetic Adaptive Card, native HTML, or hybrid "
                    "card + Copy tests without generating a TAP."
                )
            self._status.setText(
                "Destination verified. Click Send test message… to review participants "
                f"and confirm the harmless Checkpoint A message.{extra}"
            )
            self._sync_send_buttons()
            return
        self._destination.setText("Destination: unavailable.")
        self._status.setText(f"{diagnostic_line}\n{result.detail}\n{stats}")
        self._send_button.setEnabled(False)
        self._synthetic_card_test.setEnabled(False)
        self._synthetic_codeblock_test.setEnabled(False)
        self._synthetic_hybrid_test.setEnabled(False)
        self._synthetic_hybrid_two_test.setEnabled(False)

    def _on_synthetic_card_test_completed(self, result: object) -> None:
        assert isinstance(result, TeamsTapShareSendResult)
        self._set_busy(False)
        message_id = result.graph_result.message_id or "—"
        self._status.setText(
            f"{result.delivery_note}\n"
            f"HTTP {result.graph_result.http_status} · message id={message_id}\n"
            "Inspect the Teams conversation to confirm rendering and copy behavior."
        )
        self._sync_send_buttons()

    def _on_send_completed(self, result: object) -> None:
        assert isinstance(result, TeamsCheckpointSendResult)
        self._set_busy(False)
        message_id = result.graph_result.message_id or "—"
        request_id = result.graph_result.request_id or "—"
        self._status.setText(
            f"{result.delivery_note}\n"
            f"HTTP {result.graph_result.http_status} · message id={message_id} · "
            f"request-id={request_id}\n"
            "Confirm the message appears in your Teams client."
        )
        self._sync_send_buttons()

    def _on_operation_failed(self, message: str) -> None:
        self._set_busy(False)
        self._destination.setText("Destination: unavailable.")
        self._status.setText(message)
        self._send_button.setEnabled(False)
        self._synthetic_card_test.setEnabled(False)
        self._synthetic_codeblock_test.setEnabled(False)
        self._synthetic_hybrid_test.setEnabled(False)
        self._synthetic_hybrid_two_test.setEnabled(False)

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        self._busy = busy
        self._discover_button.setEnabled(not busy)
        self._sync_send_buttons()
        self._self_mode.setEnabled(not busy)
        self._test_user_mode.setEnabled(not busy)
        self._test_user_upn.setEnabled(self._test_user_mode.isChecked() and not busy)
        if busy:
            self._progress.show()
            if message:
                self._status.setText(message)
        else:
            self._progress.hide()

    def reject(self) -> None:
        self._controller.clear_destination()
        super().reject()


def _diagnostic_label(diagnostic: TeamsDiscoveryDiagnostic) -> str:
    labels = {
        TeamsDiscoveryDiagnostic.NO_CHATS_RETURNED: "Diagnosis: No chats returned.",
        TeamsDiscoveryDiagnostic.NO_QUALIFYING_SELF_CHAT: "Diagnosis: No qualifying self-chat.",
        TeamsDiscoveryDiagnostic.NO_QUALIFYING_ONE_TO_ONE: "Diagnosis: No qualifying one-on-one chat.",
        TeamsDiscoveryDiagnostic.INCOMPLETE_MEMBERSHIP_DATA: "Diagnosis: Incomplete membership data.",
        TeamsDiscoveryDiagnostic.PAGINATION_LIMIT_REACHED: "Diagnosis: Pagination safety limit reached.",
        TeamsDiscoveryDiagnostic.AUTHORIZATION_FAILURE: "Diagnosis: Teams licensing or Graph authorization failure.",
        TeamsDiscoveryDiagnostic.AMBIGUOUS_MATCH: "Diagnosis: Ambiguous chat match.",
        TeamsDiscoveryDiagnostic.TEST_USER_NOT_FOUND: "Diagnosis: Test user not found.",
        TeamsDiscoveryDiagnostic.TEST_USER_NOT_ELIGIBLE: "Diagnosis: Test user not eligible.",
        TeamsDiscoveryDiagnostic.CONVERSATION_NOT_FOUND: "Diagnosis: Existing conversation not found.",
        TeamsDiscoveryDiagnostic.SESSION_MISMATCH: "Diagnosis: Session identity mismatch.",
    }
    return labels.get(diagnostic, "Diagnosis: Destination unavailable.")
