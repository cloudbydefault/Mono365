"""Advanced deployment identity setup and Deployment Assistant."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt6.QtWidgets import (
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
from mono365.deployment.errors import DeploymentError
from mono365.deployment.models import DeploymentReadiness, ReadinessState
from mono365.deployment.permission_catalog import LOCALHOST_REDIRECT_URI
from mono365.deployment.service import (
    ADMIN_CONSENT_ALREADY_COMPLETE,
    ADMIN_CONSENT_VERIFIED,
    NO_CHANGES_REQUIRED,
    RECONNECT_MESSAGE,
    DeploymentAssistantService,
    readiness_from_inspect,
)
from mono365.ui.deployment_review import DeploymentReviewDialog

CONFIGURE_CONFIRMATION = "CONFIGURE APP"
CONSENT_CONFIRMATION = "GRANT CONSENT"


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
        synchronous: bool = False,
        thread_pool: QThreadPool | None = None,
        graph_connected: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Deployment Setup")
        self.resize(560, 720)
        self._assistant = assistant or DeploymentAssistantService()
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
        layout.addWidget(buttons)
        self._result: DeploymentConfig | None = None
        self.check_button.clicked.connect(self._on_check)
        self.configure_button.clicked.connect(self._on_configure)
        self.consent_button.clicked.connect(self._on_consent)
        self.reconnect_button.clicked.connect(self._on_reconnect)
        self._review_handler: Callable[..., bool] | None = None
        self.tenant_id.textChanged.connect(self._refresh_action_enabled)
        self.client_id.textChanged.connect(self._refresh_action_enabled)
        self._refresh_action_enabled()

    @property
    def deployment(self) -> DeploymentConfig | None:
        return self._result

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
