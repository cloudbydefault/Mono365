"""Advanced deployment identity setup and Deployment Assistant."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    validate_teams_export_configuration,
)
from mono365.deployment.errors import DeploymentError
from mono365.deployment.models import DeploymentReadiness, ReadinessState
from mono365.deployment.permission_catalog import LOCALHOST_REDIRECT_URI
from mono365.deployment.application_permissions import TEAMS_EXPORT_APPLICATION_ACCESS_NOTE
from mono365.deployment.models import TeamsExportReadiness
from mono365.deployment.service import (
    ADMIN_CONSENT_ALREADY_COMPLETE,
    ADMIN_CONSENT_VERIFIED,
    NO_CHANGES_REQUIRED,
    RECONNECT_MESSAGE,
    DeploymentAssistantService,
    readiness_from_inspect,
)
from mono365.teams.export.auth.probe import probe_client_credentials
from mono365.teams.export.deployment_service import (
    TeamsExportAssistantService,
    TeamsExportConfigurePrepare,
    TeamsExportConsentPrepare,
)
from mono365.ui.deployment_review import DeploymentReviewDialog
from mono365.ui.teams_export_client_secret_dialog import TeamsExportClientSecretDialog

CONFIGURE_CONFIRMATION = "CONFIGURE APP"
CONSENT_CONFIRMATION = "GRANT CONSENT"
EXPORT_CONFIGURE_CONFIRMATION = "CONFIGURE EXPORT APP"
EXPORT_CONSENT_CONFIRMATION = "GRANT APPLICATION CONSENT"


class _AssistantSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _AssistantWorker(QRunnable):
    def __init__(self, operation: Callable[[], object]) -> None:
        super().__init__()
        self.signals = _AssistantSignals()
        self._operation = operation

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:
            self.signals.failed.emit(self, str(error))
        else:
            self.signals.completed.emit(self, value)


class DeploymentSetupDialog(QDialog):
    reconnect_requested = pyqtSignal()

    def __init__(
        self,
        deployment: DeploymentConfig | None = None,
        parent=None,
        *,
        assistant: DeploymentAssistantService | None = None,
        teams_export_assistant: TeamsExportAssistantService | None = None,
        teams_export_config: TeamsExportDeploymentConfig | None = None,
        synchronous: bool = False,
        thread_pool: QThreadPool | None = None,
        graph_connected: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Deployment Setup")
        self.resize(560, 720)
        self._assistant = assistant or DeploymentAssistantService()
        self._teams_export_assistant = (
            teams_export_assistant or TeamsExportAssistantService()
        )
        self._teams_export_readiness: TeamsExportReadiness | None = None
        self._pending_export_configure: TeamsExportConfigurePrepare | None = None
        self._pending_export_consent: TeamsExportConsentPrepare | None = None
        self._pending_export_deployment: DeploymentConfig | None = None
        self._pending_export_config: TeamsExportDeploymentConfig | None = None
        self._synchronous = synchronous
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._workers: set[_AssistantWorker] = set()
        self._busy = False
        self._readiness: DeploymentReadiness | None = None
        self._graph_connected = graph_connected
        intro = QLabel(
            "These values identify the Mono365 Entra application and allowed tenant. "
            "They are deployment configuration, not credentials. Mono365 does not "
            "create the App Registration."
        )
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        self.organization_name = QLineEdit()
        self.organization_name.setPlaceholderText("Organization name (optional)")
        self.tenant_id = QLineEdit()
        self.tenant_id.setPlaceholderText("Tenant ID (GUID)")
        self.client_id = QLineEdit()
        self.client_id.setPlaceholderText("Application / Client ID (GUID)")
        self.feedback = QLabel()
        self.feedback.setObjectName("Muted")
        self.feedback.setWordWrap(True)

        readiness_title = QLabel("Deployment readiness")
        readiness_title.setObjectName("PanelTitle")
        hint = QLabel(
            "Check configuration is read-only. Configure permissions and Grant admin "
            "consent each require an explicit one-shot administrative Graph PowerShell "
            "sign-in. They are not the normal Mono365 session."
        )
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        self.status_summary = QLabel("Status — not checked")
        self.status_summary.setWordWrap(True)
        self.app_status = QLabel("App registration")
        self.tenant_status = QLabel("Tenant")
        self.redirect_status = QLabel("Desktop redirect URI")
        self.public_client_status = QLabel("Public client")
        self.permission_status = QLabel("API permissions")
        self.consent_status = QLabel("Admin consent")
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText(
            "Technical details appear after Check configuration."
        )
        self.details.setMinimumHeight(120)

        actions = QHBoxLayout()
        self.check_button = QPushButton("Check configuration")
        self.configure_button = QPushButton("Configure missing permissions")
        self.consent_button = QPushButton("Grant admin consent…")
        self.reconnect_button = QPushButton("Sign out and reconnect")
        self.reconnect_button.setEnabled(False)
        actions.addWidget(self.check_button)
        actions.addWidget(self.configure_button)
        actions.addWidget(self.consent_button)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        if deployment is not None:
            self.organization_name.setText(deployment.organization_name or "")
            self.tenant_id.setText(deployment.tenant_id)
            self.client_id.setText(deployment.client_id)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.organization_name)
        layout.addWidget(self.tenant_id)
        layout.addWidget(self.client_id)
        layout.addWidget(self.feedback)
        layout.addWidget(readiness_title)
        layout.addWidget(hint)
        layout.addWidget(self.status_summary)
        layout.addWidget(self.app_status)
        layout.addWidget(self.tenant_status)
        layout.addWidget(self.redirect_status)
        layout.addWidget(self.public_client_status)
        layout.addWidget(self.permission_status)
        layout.addWidget(self.consent_status)
        layout.addLayout(actions)
        layout.addWidget(self.reconnect_button)
        layout.addWidget(self.details, 1)

        export_title = QLabel("Teams Chat Export (optional)")
        export_title.setObjectName("PanelTitle")
        export_hint = QLabel(
            "Separate confidential application with Chat.Read.All application permission. "
            "Tenant is inherited from deployment above. Client secrets are never stored."
        )
        export_hint.setWordWrap(True)
        export_hint.setObjectName("Muted")
        self.export_enabled = QCheckBox("Enable Teams Chat Export capability")
        self.export_client_id = QLineEdit()
        self.export_client_id.setPlaceholderText("Teams Export application client ID (GUID)")
        self.export_status = QLabel("Teams export — disabled")
        self.export_status.setWordWrap(True)
        self.export_app_status = QLabel("Application registration")
        self.export_tenant_status = QLabel("Tenant inheritance")
        self.export_permission_status = QLabel("Chat.Read.All (application)")
        self.export_consent_status = QLabel("Admin consent (application)")
        self.export_auth_status = QLabel("Authentication test")
        self.export_details = QPlainTextEdit()
        self.export_details.setReadOnly(True)
        self.export_details.setMaximumHeight(96)
        self.export_details.setPlaceholderText(TEAMS_EXPORT_APPLICATION_ACCESS_NOTE)
        export_actions = QHBoxLayout()
        self.export_check_button = QPushButton("Check Teams export…")
        self.export_configure_button = QPushButton("Configure Chat.Read.All…")
        self.export_consent_button = QPushButton("Grant application consent…")
        self.export_auth_button = QPushButton("Test authentication…")
        export_actions.addWidget(self.export_check_button)
        export_actions.addWidget(self.export_configure_button)
        export_actions.addWidget(self.export_consent_button)
        export_actions.addWidget(self.export_auth_button)
        layout.addWidget(export_title)
        layout.addWidget(export_hint)
        layout.addWidget(self.export_enabled)
        layout.addWidget(self.export_client_id)
        layout.addWidget(self.export_status)
        layout.addWidget(self.export_app_status)
        layout.addWidget(self.export_tenant_status)
        layout.addWidget(self.export_permission_status)
        layout.addWidget(self.export_consent_status)
        layout.addWidget(self.export_auth_status)
        layout.addLayout(export_actions)
        layout.addWidget(self.export_details)
        layout.addWidget(buttons)
        self._result: DeploymentConfig | None = None
        self._teams_export_result: TeamsExportDeploymentConfig | None = None
        if teams_export_config is not None:
            self.export_enabled.setChecked(teams_export_config.enabled)
            if teams_export_config.application_client_id:
                self.export_client_id.setText(teams_export_config.application_client_id)
        self.check_button.clicked.connect(self._on_check)
        self.configure_button.clicked.connect(self._on_configure)
        self.consent_button.clicked.connect(self._on_consent)
        self.reconnect_button.clicked.connect(self._on_reconnect)
        self._review_handler: Callable[..., bool] | None = None
        self.tenant_id.textChanged.connect(self._refresh_action_enabled)
        self.client_id.textChanged.connect(self._refresh_action_enabled)
        self.export_enabled.toggled.connect(self._refresh_action_enabled)
        self.export_client_id.textChanged.connect(self._refresh_action_enabled)
        self.export_check_button.clicked.connect(self._on_export_check)
        self.export_configure_button.clicked.connect(self._on_export_configure)
        self.export_consent_button.clicked.connect(self._on_export_consent)
        self.export_auth_button.clicked.connect(self._on_export_auth_test)
        self._refresh_action_enabled()

    @property
    def deployment(self) -> DeploymentConfig | None:
        return self._result

    @property
    def teams_export_config(self) -> TeamsExportDeploymentConfig | None:
        return self._teams_export_result

    @property
    def teams_export_readiness(self) -> TeamsExportReadiness | None:
        return self._teams_export_readiness

    @property
    def readiness(self) -> DeploymentReadiness | None:
        return self._readiness

    def _current_deployment(self) -> DeploymentConfig | None:
        try:
            return DeploymentConfig(
                tenant_id=self.tenant_id.text().strip(),
                client_id=self.client_id.text().strip(),
                organization_name=self.organization_name.text().strip() or None,
            )
        except ValueError:
            return None

    def _refresh_action_enabled(self) -> None:
        configured = self._current_deployment() is not None
        enabled = configured and not self._busy
        self.check_button.setEnabled(enabled)
        self.configure_button.setEnabled(enabled)
        self.consent_button.setEnabled(enabled)
        export_on = self.export_enabled.isChecked()
        export_enabled = configured and not self._busy
        self.export_check_button.setEnabled(export_enabled and export_on)
        self.export_configure_button.setEnabled(export_enabled and export_on)
        self.export_consent_button.setEnabled(export_enabled and export_on)
        self.export_auth_button.setEnabled(
            export_enabled and export_on and bool(self.export_client_id.text().strip())
        )
        self.export_client_id.setEnabled(export_on)

    def _current_teams_export_config(self) -> TeamsExportDeploymentConfig:
        client_text = self.export_client_id.text().strip()
        client = client_text or None
        config = TeamsExportDeploymentConfig(
            enabled=self.export_enabled.isChecked(),
            application_client_id=client,
        )
        deployment = self._current_deployment()
        if deployment is not None:
            validate_teams_export_configuration(deployment, config)
        return config

    def _save(self) -> None:
        try:
            self._result = DeploymentConfig(
                tenant_id=self.tenant_id.text().strip(),
                client_id=self.client_id.text().strip(),
                organization_name=self.organization_name.text().strip() or None,
            )
        except ValueError as error:
            self.feedback.setText(str(error))
            return
        try:
            self._teams_export_result = self._current_teams_export_config()
        except ValueError as error:
            self.feedback.setText(str(error))
            return
        self.accept()

    def _on_check(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            self.feedback.setText("Enter a valid Tenant ID and Client ID first.")
            return
        self._run("check", lambda: self._assistant.inspect(deployment))

    def _on_configure(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            return
        try:
            inspect_payload = self._assistant.runner.inspect(
                expected_tenant_id=deployment.tenant_id,
                client_id=deployment.client_id,
            )
        except DeploymentError as error:
            self._show_error(str(error))
            return
        readiness = readiness_from_inspect(inspect_payload, deployment)
        self._render_readiness(readiness)
        if readiness.state is ReadinessState.BLOCKED:
            return
        try:
            plan = self._assistant.plan_configure(readiness, inspect_payload)
        except DeploymentError as error:
            self._show_error(str(error))
            return
        if plan.no_changes_required:
            self.feedback.setText(NO_CHANGES_REQUIRED)
            return
        body_lines = [
            f"Mono365 App Registration: {readiness.app_display_name or deployment.client_id}",
            f"Add {len(plan.missing_scopes)} missing Microsoft Graph delegated permissions",
            "",
        ]
        if plan.missing_scopes:
            body_lines.extend(plan.missing_scopes)
        if plan.public_client_redirect_uris is not None:
            body_lines.extend(["", f"Add desktop redirect URI {LOCALHOST_REDIRECT_URI}"])
        if plan.is_fallback_public_client:
            body_lines.extend(["", "Enable public client (installed app) flow"])
        if not self._confirm_review(
            title="Configure missing permissions",
            headline="Review the App Registration changes before continuing.",
            body="\n".join(body_lines),
            token=CONFIGURE_CONFIRMATION,
        ):
            return
        self._run(
            "configure",
            lambda: self._assistant.configure(
                deployment, inspect_payload=inspect_payload
            ),
        )

    def _on_consent(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            return
        try:
            inspect_payload = self._assistant.runner.inspect(
                expected_tenant_id=deployment.tenant_id,
                client_id=deployment.client_id,
            )
        except DeploymentError as error:
            self._show_error(str(error))
            return
        readiness = readiness_from_inspect(inspect_payload, deployment)
        self._render_readiness(readiness)
        if readiness.state is ReadinessState.BLOCKED:
            return
        try:
            plan = self._assistant.plan_consent(readiness, inspect_payload)
        except DeploymentError as error:
            self._show_error(str(error))
            return
        if plan.already_complete:
            self.feedback.setText(ADMIN_CONSENT_ALREADY_COMPLETE)
            return
        body = "\n".join(
            [
                "This grants tenant-wide delegated consent for Mono365 to the selected "
                "Microsoft Graph permissions.",
                "",
                *plan.missing_scopes,
                "",
                "Existing admin consent scopes are preserved. Consent is not granted "
                "automatically when API permissions are added.",
            ]
        )
        if not self._confirm_review(
            title="Grant admin consent",
            headline=(
                "This grants tenant-wide delegated consent for Mono365 to the selected "
                "Microsoft Graph permissions."
            ),
            body=body,
            token=CONSENT_CONFIRMATION,
            warning=True,
        ):
            return
        self._run(
            "consent",
            lambda: self._assistant.grant_consent(
                deployment, inspect_payload=inspect_payload
            ),
        )

    def _on_reconnect(self) -> None:
        if not self._graph_connected:
            self.reconnect_requested.emit()
            return
        answer = QMessageBox.question(
            self,
            "Sign out and reconnect",
            "Sign out of the current Mono365 Graph session and sign in again?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.reconnect_requested.emit()

    def _confirm_review(
        self,
        *,
        title: str,
        headline: str,
        body: str,
        token: str,
        warning: bool = False,
    ) -> bool:
        if self._review_handler is not None:
            return self._review_handler(
                title=title,
                headline=headline,
                body=body,
                token=token,
                warning=warning,
            )
        dialog = DeploymentReviewDialog(
            title=title,
            headline=headline,
            body=body,
            confirmation_token=token,
            parent=self,
            warning=warning,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted

    def _run(self, _name: str, operation: Callable[[], object]) -> None:
        self._set_busy(True)
        if self._synchronous:
            try:
                value = operation()
            except Exception as error:
                self._finish_error(str(error))
            else:
                self._finish_success(value)
            return
        worker = _AssistantWorker(operation)
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._worker_completed, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.failed.connect(
            self._worker_failed, Qt.ConnectionType.QueuedConnection
        )
        self._thread_pool.start(worker)

    def _worker_completed(self, worker: object, value: object) -> None:
        self._workers.discard(worker)  # type: ignore[arg-type]
        self._finish_success(value)

    def _worker_failed(self, worker: object, message: str) -> None:
        self._workers.discard(worker)  # type: ignore[arg-type]
        self._finish_error(message)

    def _finish_success(self, value: object) -> None:
        self._set_busy(False)
        if isinstance(value, DeploymentReadiness):
            self._render_readiness(value)
            self.feedback.setText(value.operator_message)
            if value.reconnect_required:
                self.reconnect_button.setEnabled(True)
                if ADMIN_CONSENT_VERIFIED.casefold() in value.operator_message.casefold():
                    self.consent_status.setText(
                        f"Admin consent           {value.consent_count} / {value.consent_total}  ✓ verified"
                    )
        elif isinstance(value, TeamsExportConfigurePrepare):
            self._on_export_configure_prepared(value)
        elif isinstance(value, TeamsExportConsentPrepare):
            self._on_export_consent_prepared(value)
        elif isinstance(value, TeamsExportReadiness):
            self._render_teams_export_readiness(value)
            self.export_status.setText(value.operator_message)
        elif isinstance(value, tuple) and len(value) == 2:
            readiness, detail = value
            if isinstance(readiness, TeamsExportReadiness):
                self._render_teams_export_readiness(readiness)
                self.export_status.setText(detail)
                self.export_auth_status.setText(f"Authentication test     {detail}")
        else:
            self.feedback.setText(str(value))

    def _finish_error(self, message: str) -> None:
        self._set_busy(False)
        self._show_error(message)

    def _show_error(self, message: str) -> None:
        self.feedback.setText(message)
        self.status_summary.setText("Status — Error")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_action_enabled()
        if busy:
            self.feedback.setText(
                "Waiting for administrative Graph PowerShell sign-in…"
            )

    def _render_readiness(self, readiness: DeploymentReadiness) -> None:
        self._readiness = readiness
        mark = {
            ReadinessState.READY: "Ready",
            ReadinessState.MISSING: "Missing",
            ReadinessState.PARTIAL: "Partial",
            ReadinessState.BLOCKED: "Blocked",
            ReadinessState.ERROR: "Error",
        }[readiness.state]
        self.status_summary.setText(f"Status — {mark}")
        if readiness.state is ReadinessState.BLOCKED:
            self.app_status.setText("App registration        —")
            self.tenant_status.setText("Tenant                  ✗ Wrong tenant")
            self.redirect_status.setText("Desktop redirect URI    —")
            self.public_client_status.setText("Public client           —")
            self.permission_status.setText("API permissions         —")
            self.consent_status.setText("Admin consent           —")
        else:
            app_name = readiness.app_display_name or "Found"
            self.app_status.setText(
                "App registration        "
                + ("✓ " + app_name if readiness.app_found else "✗ Missing")
            )
            self.tenant_status.setText(
                "Tenant                  ✓ Correct"
                if readiness.tenant_matches
                else "Tenant                  ✗ Wrong tenant"
            )
            self.redirect_status.setText(
                "Desktop redirect URI    ✓ " + LOCALHOST_REDIRECT_URI
                if readiness.desktop.localhost_redirect
                else "Desktop redirect URI    ✗ Missing"
            )
            self.public_client_status.setText(
                "Public client           ✓"
                if readiness.desktop.public_client
                else "Public client           ✗ Missing"
            )
            self.permission_status.setText(
                f"API permissions         {readiness.permission_count} / {readiness.permission_total}"
            )
            self.consent_status.setText(
                f"Admin consent           {readiness.consent_count} / {readiness.consent_total}"
            )
        self.details.setPlainText("\n".join(readiness.details))
        if readiness.is_ready:
            org = (
                self.organization_name.text().strip()
                or readiness.app_display_name
                or "Mono365"
            )
            self.status_summary.setText(
                "\n".join(
                    [
                        "Mono365 Deployment",
                        f"Tenant       ✓ {org}",
                        f"App          ✓ {readiness.app_display_name or 'Mono365'}",
                        f"Client ID    {readiness.client_id}",
                        "Desktop auth ✓ Ready",
                        f"Permissions  ✓ {readiness.permission_count} / {readiness.permission_total}",
                        f"Admin consent ✓ {readiness.consent_count} / {readiness.consent_total}",
                        "Status       READY",
                    ]
                )
            )
        if readiness.reconnect_required:
            self.reconnect_button.setEnabled(True)
            if RECONNECT_MESSAGE not in (self.feedback.text() or ""):
                self.feedback.setText(readiness.operator_message)

    def _on_export_check(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            return
        try:
            export_config = self._current_teams_export_config()
        except ValueError as error:
            self._show_export_error(str(error))
            return
        self._run(
            "export_check",
            lambda: self._teams_export_assistant.inspect(deployment, export_config),
        )

    def _on_export_configure(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            return
        try:
            export_config = self._current_teams_export_config()
        except ValueError as error:
            self._show_export_error(str(error))
            return
        if not export_config.application_client_id:
            self.export_status.setText("Enter the Teams Export application client ID.")
            return
        self._pending_export_deployment = deployment
        self._pending_export_config = export_config
        self._run(
            "export_prepare_configure",
            lambda: self._teams_export_assistant.prepare_configure(
                deployment, export_config
            ),
        )

    def _on_export_configure_prepared(self, prepare: TeamsExportConfigurePrepare) -> None:
        self._render_teams_export_readiness(prepare.readiness)
        if prepare.plan.no_changes_required:
            self.export_status.setText(NO_CHANGES_REQUIRED)
            return
        client_id = prepare.readiness.export_client_id or ""
        body = "\n".join(
            [
                TEAMS_EXPORT_APPLICATION_ACCESS_NOTE,
                "",
                f"Application: {prepare.readiness.app_display_name or client_id}",
                "Add Microsoft Graph application permission:",
                *prepare.plan.missing_roles,
                "",
                "This does not modify the Mono365 public desktop client.",
            ]
        )
        if not self._confirm_review(
            title="Configure Teams Export application permission",
            headline="Review application permission changes before continuing.",
            body=body,
            token=EXPORT_CONFIGURE_CONFIRMATION,
            warning=True,
        ):
            return
        deployment = self._pending_export_deployment
        export_config = self._pending_export_config
        if deployment is None or export_config is None:
            return
        snapshot = prepare
        self._run(
            "export_configure",
            lambda: self._teams_export_assistant.execute_configure(
                deployment,
                export_config,
                prepare=snapshot,
            ),
        )

    def _on_export_consent(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            return
        try:
            export_config = self._current_teams_export_config()
        except ValueError as error:
            self._show_export_error(str(error))
            return
        if not export_config.application_client_id:
            self.export_status.setText("Enter the Teams Export application client ID.")
            return
        self._pending_export_deployment = deployment
        self._pending_export_config = export_config
        self._run(
            "export_prepare_consent",
            lambda: self._teams_export_assistant.prepare_consent(
                deployment, export_config
            ),
        )

    def _on_export_consent_prepared(self, prepare: TeamsExportConsentPrepare) -> None:
        self._render_teams_export_readiness(prepare.readiness)
        if prepare.plan.already_complete:
            self.export_status.setText(ADMIN_CONSENT_ALREADY_COMPLETE)
            return
        body = "\n".join(
            [
                TEAMS_EXPORT_APPLICATION_ACCESS_NOTE,
                "",
                "This grants tenant-wide application consent for Chat.Read.All.",
                *prepare.plan.missing_roles,
                "",
                "Delegated Mono365 consent is unchanged.",
            ]
        )
        if not self._confirm_review(
            title="Grant Teams Export application consent",
            headline="This grants tenant-wide Chat.Read.All application access.",
            body=body,
            token=EXPORT_CONSENT_CONFIRMATION,
            warning=True,
        ):
            return
        deployment = self._pending_export_deployment
        export_config = self._pending_export_config
        if deployment is None or export_config is None:
            return
        snapshot = prepare
        self._run(
            "export_consent",
            lambda: self._teams_export_assistant.execute_consent(
                deployment,
                export_config,
                prepare=snapshot,
            ),
        )

    def _on_export_auth_test(self) -> None:
        deployment = self._current_deployment()
        if deployment is None:
            return
        export_config = self._current_teams_export_config()
        client_id = export_config.application_client_id
        if not client_id:
            return
        dialog = TeamsExportClientSecretDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        secret = dialog.client_secret
        if not secret:
            return

        def _probe() -> tuple[TeamsExportReadiness, str]:
            try:
                result = probe_client_credentials(
                    tenant_id=deployment.tenant_id,
                    client_id=client_id,
                    client_secret=secret,
                    expected_tenant_id=deployment.tenant_id,
                )
            finally:
                secret_container = secret
                del secret_container
            readiness = self._teams_export_assistant.inspect(deployment, export_config)
            updated = TeamsExportReadiness(
                state=readiness.state,
                enabled=readiness.enabled,
                expected_tenant_id=readiness.expected_tenant_id,
                export_client_id=readiness.export_client_id,
                authenticated_tenant_id=readiness.authenticated_tenant_id,
                account=readiness.account,
                app_found=readiness.app_found,
                app_display_name=readiness.app_display_name,
                application_object_id=readiness.application_object_id,
                service_principal_present=readiness.service_principal_present,
                tenant_matches=readiness.tenant_matches,
                missing_app_roles=readiness.missing_app_roles,
                missing_app_role_consent=readiness.missing_app_role_consent,
                auth_test_status=result.detail,
                operator_message=result.detail,
                details=readiness.details,
            )
            return updated, result.detail

        self._run("export_auth", _probe)

    def _show_export_error(self, message: str) -> None:
        self.export_status.setText(message)

    def _render_teams_export_readiness(self, readiness: TeamsExportReadiness) -> None:
        self._teams_export_readiness = readiness
        if not readiness.enabled:
            self.export_status.setText("Teams export — disabled")
            self.export_app_status.setText("Application registration    —")
            self.export_tenant_status.setText(
                f"Tenant inheritance        ✓ {readiness.expected_tenant_id}"
            )
            self.export_permission_status.setText("Chat.Read.All             —")
            self.export_consent_status.setText("Admin consent             —")
            self.export_auth_status.setText("Authentication test       —")
            self.export_details.setPlainText("\n".join(readiness.details))
            return
        mark = readiness.state.value.title()
        self.export_status.setText(f"Teams export — {mark}")
        self.export_app_status.setText(
            "Application registration  "
            + (
                f"✓ {readiness.app_display_name}"
                if readiness.app_found
                else "✗ Missing"
            )
        )
        self.export_tenant_status.setText(
            "Tenant inheritance        ✓ Same as deployment"
            if readiness.tenant_matches
            else "Tenant inheritance        ✗ Wrong tenant"
        )
        missing_roles = ", ".join(readiness.missing_app_roles) or "✓"
        missing_consent = ", ".join(readiness.missing_app_role_consent) or "✓"
        self.export_permission_status.setText(
            f"Chat.Read.All             {missing_roles}"
        )
        self.export_consent_status.setText(f"Admin consent             {missing_consent}")
        auth_line = readiness.auth_test_status or "Not tested"
        self.export_auth_status.setText(f"Authentication test       {auth_line}")
        self.export_details.setPlainText("\n".join(readiness.details))
