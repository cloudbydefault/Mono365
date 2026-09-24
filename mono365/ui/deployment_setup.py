"""Advanced deployment identity setup (not part of normal operator sign-in)."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from mono365.core.deployment import DeploymentConfig


class DeploymentSetupDialog(QDialog):
    def __init__(
        self,
        deployment: DeploymentConfig | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Deployment Setup")
        self.resize(520, 320)
        intro = QLabel(
            "These values identify the Mono365 Entra application and allowed tenant. "
            "They are deployment configuration, not credentials."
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
        layout.addWidget(buttons)
        self._result: DeploymentConfig | None = None

    @property
    def deployment(self) -> DeploymentConfig | None:
        return self._result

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
