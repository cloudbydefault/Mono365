"""Settings panel for persistent Teams TAP sharing authorization."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from mono365.core.deployment import DeploymentConfig, organization_label
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.teams.tap_sharing_authorization_store import (
    TapSharingAuthorizationStore,
    TapSharingAuthorizationStoreError,
    _try_canonical_uuid,
)
from mono365.teams.tap_sharing_policy import (
    TapSharingAuthorizationSource,
    evaluate_tap_sharing_authorization,
)

_ENABLE_CONFIRMATION = (
    "Real Temporary Access Pass credentials will be transmitted through Microsoft Teams. "
    "I confirm that my organization has authorized this workflow for the displayed tenant."
)
_EXPLANATION = (
    "When enabled, Mono365 may send real Temporary Access Pass values to a verified "
    "coworker in Microsoft Teams after you confirm the recipient. This stores only your "
    "local opt-in for the signed-in tenant and operator. TAP values, Teams messages, and "
    "access tokens are not saved in this setting."
)
_LEGACY_STATUS = "Status: Enabled via legacy environment"
_LEGACY_FEEDBACK = (
    "Workstation environment variables currently authorize TAP sharing for this tenant. "
    "Use Disable for this operator to revoke that authorization, or enable the checkbox "
    "above to migrate to the persistent in-app setting."
)


class TeamsTapSharingSettingsPanel(QFrame):
    """Teams integration controls for operator-controlled TAP sharing."""

    def __init__(
        self,
        store: TapSharingAuthorizationStore,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._store = store
        self._deployment: DeploymentConfig | None = None
        self._connection: GraphConnection | None = None
        self._syncing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(8)

        title = QLabel("TEAMS INTEGRATION")
        title.setObjectName("PanelTitle")
        layout.addWidget(title)

        section = QLabel("Temporary Access Pass sharing")
        section.setObjectName("SectionHeading")
        layout.addWidget(section)

        intro = QLabel(_EXPLANATION)
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        layout.addWidget(intro)

        self._tenant_label = QLabel("Tenant: sign in to Microsoft Graph to manage this setting.")
        self._tenant_label.setWordWrap(True)
        layout.addWidget(self._tenant_label)

        self._organization_label = QLabel("Organization: —")
        self._organization_label.setWordWrap(True)
        self._organization_label.setObjectName("Muted")
        layout.addWidget(self._organization_label)

        self._status_label = QLabel("Status: Disabled")
        self._status_label.setObjectName("TeamsTapSharingStatus")
        layout.addWidget(self._status_label)

        self._toggle = QCheckBox("Allow real TAP sharing via Teams")
        self._toggle.setObjectName("TeamsTapSharingToggle")
        self._toggle.toggled.connect(self._on_toggle_changed)
        layout.addWidget(self._toggle)

        self._legacy_revoke_button = QPushButton("Disable for this operator")
        self._legacy_revoke_button.setObjectName("TeamsTapSharingLegacyRevoke")
        self._legacy_revoke_button.hide()
        self._legacy_revoke_button.clicked.connect(self._revoke_legacy_authorization)
        layout.addWidget(self._legacy_revoke_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self._feedback = QLabel()
        self._feedback.setWordWrap(True)
        self._feedback.setObjectName("Muted")
        layout.addWidget(self._feedback)

        self.set_graph_connection(None, None)

    def set_graph_connection(
        self,
        connection: GraphConnection | None,
        deployment: DeploymentConfig | None,
    ) -> None:
        self._connection = connection
        self._deployment = deployment
        self._refresh()

    def _refresh(self) -> None:
        self._syncing = True
        try:
            self._feedback.clear()
            session = (
                self._connection.session
                if self._connection is not None
                else None
            )
            connected = (
                self._connection is not None
                and self._connection.state is GraphConnectionState.CONNECTED
                and session is not None
            )
            if not connected or session is None:
                self._tenant_label.setText(
                    "Tenant: sign in to Microsoft Graph to manage this setting."
                )
                self._organization_label.setText("Organization: —")
                self._status_label.setText("Status: Disabled")
                self._toggle.setChecked(False)
                self._toggle.setEnabled(False)
                self._legacy_revoke_button.hide()
                return

            org = organization_label(self._deployment) if self._deployment else "—"
            self._tenant_label.setText(f"Tenant: {session.tenant_id}")
            self._organization_label.setText(f"Organization: {org}")
            operator_id = (
                session.operator.object_id.strip()
                if session.operator is not None
                else ""
            )
            operator_uuid = (
                _try_canonical_uuid(operator_id, "operator_object_id")
                if operator_id
                else None
            )
            if not operator_uuid:
                self._status_label.setText("Status: Disabled")
                self._toggle.setChecked(False)
                self._toggle.setEnabled(False)
                self._feedback.setText(
                    "Operator identity is unavailable for this session. Sign out and "
                    "sign in again before changing TAP sharing authorization."
                )
                self._legacy_revoke_button.hide()
                return

            self._toggle.setEnabled(True)
            status = evaluate_tap_sharing_authorization(session, store=self._store)
            if status.configuration_read_failed:
                self._status_label.setText("Status: Disabled")
                self._toggle.setChecked(False)
                self._toggle.setEnabled(False)
                self._feedback.setText(status.summary)
                self._legacy_revoke_button.hide()
                return

            if status.explicit_revocation:
                self._toggle.setChecked(False)
                self._status_label.setText("Status: Disabled")
                self._legacy_revoke_button.hide()
                return

            if status.persistent_setting_enabled:
                self._toggle.setChecked(True)
                self._status_label.setText("Status: Enabled")
                self._legacy_revoke_button.hide()
                return

            if status.authorization_source is TapSharingAuthorizationSource.LEGACY_ENV:
                self._toggle.setChecked(False)
                self._status_label.setText(_LEGACY_STATUS)
                self._feedback.setText(_LEGACY_FEEDBACK)
                self._legacy_revoke_button.show()
                return

            self._toggle.setChecked(False)
            self._status_label.setText("Status: Disabled")
            self._legacy_revoke_button.hide()
        finally:
            self._syncing = False

    def _on_toggle_changed(self, checked: bool) -> None:
        if self._syncing:
            return
        session = (
            self._connection.session
            if self._connection is not None
            else None
        )
        if session is None or session.operator is None:
            self._refresh()
            return
        operator_id = session.operator.object_id.strip()
        operator_uuid = _try_canonical_uuid(operator_id, "operator_object_id")
        if not operator_uuid:
            self._refresh()
            return

        if checked:
            org = organization_label(self._deployment) if self._deployment else "—"
            message = (
                f"{_ENABLE_CONFIRMATION}\n\n"
                f"Tenant: {session.tenant_id}\n"
                f"Organization: {org}\n\n"
                "This acknowledgement records your local decision only. It is not "
                "independent proof of Security approval."
            )
            answer = QMessageBox.question(
                self,
                "Enable Teams TAP sharing",
                message,
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer is not QMessageBox.StandardButton.Ok:
                self._syncing = True
                self._toggle.setChecked(False)
                self._syncing = False
                return

        try:
            self._persist_enabled(session, operator_uuid, checked)
        except TapSharingAuthorizationStoreError as error:
            self._refresh()
            self._feedback.setText(str(error))
            return

        self._refresh()
        if checked:
            self._feedback.setText(
                "Teams TAP sharing enabled for this tenant and operator."
            )
        else:
            self._feedback.setText(
                "Teams TAP sharing disabled for this tenant and operator."
            )

    def _revoke_legacy_authorization(self) -> None:
        session = (
            self._connection.session
            if self._connection is not None
            else None
        )
        if session is None or session.operator is None:
            self._refresh()
            return
        operator_uuid = _try_canonical_uuid(
            session.operator.object_id.strip(),
            "operator_object_id",
        )
        if not operator_uuid:
            self._refresh()
            return
        try:
            self._persist_enabled(session, operator_uuid, False)
        except TapSharingAuthorizationStoreError as error:
            self._refresh()
            self._feedback.setText(str(error))
            return
        self._refresh()
        self._feedback.setText(
            "Teams TAP sharing disabled for this tenant and operator. "
            "Legacy environment variables no longer authorize transmission."
        )

    def _persist_enabled(
        self,
        session,
        operator_uuid: str,
        enabled: bool,
    ) -> None:
        self._store.set_enabled(
            tenant_id=session.tenant_id,
            operator_object_id=operator_uuid,
            enabled=enabled,
        )
