"""Revoke Temporary Access Pass — Tools utility."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.tap_revocation import TapRevokeOutcome
from mono365.graph.models import LiveUser
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.teams.tap_message import format_datetime_for_display
from mono365.ui.graph_state import GraphStateController
from mono365.ui.tap_revoke_confirm_dialog import TapRevokeConfirmDialog
from mono365.ui.tap_revoke_state import TapRevokeController, TapRevokeInspectPayload
from mono365.ui.theme import COLORS
from mono365.ui.widgets import PageHeader


class TapRevokeView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: TapRevokeController | None = None
        self._graph: GraphStateController | None = None
        self._connected = False
        self._tap_readwrite = False
        self._tenant_id: str | None = None
        self._user: LiveUser | None = None
        self._method: TapAuthenticationMethod | None = None

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        header = PageHeader(
            "Revoke Temporary Access Pass",
            "Verify a user, review TAP metadata, and revoke the method through "
            "Microsoft Graph. Credential values are never shown or stored.",
            trailing=back,
        )

        self._policy = QLabel()
        self._policy.setObjectName("Muted")
        self._policy.setWordWrap(True)

        lookup_row = QHBoxLayout()
        self._upn = QLineEdit()
        self._upn.setPlaceholderText("User principal name")
        self._verify = QPushButton("Verify user and load TAP")
        self._verify.clicked.connect(self._start_inspect)
        lookup_row.addWidget(self._upn, stretch=1)
        lookup_row.addWidget(self._verify)

        self._user_label = QLabel("User: not verified")
        self._user_label.setWordWrap(True)

        meta_frame = QFrame()
        meta_frame.setFrameShape(QFrame.Shape.StyledPanel)
        meta_form = QFormLayout(meta_frame)
        meta_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._status = QLabel("—")
        self._created = QLabel("—")
        self._starts = QLabel("—")
        self._expires = QLabel("—")
        self._one_time = QLabel("—")
        self._usable = QLabel("—")
        self._method_id = QLabel("—")
        self._method_id.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label, widget in (
            ("Status", self._status),
            ("Created", self._created),
            ("Valid from", self._starts),
            ("Expiration", self._expires),
            ("One-time use", self._one_time),
            ("Method usable", self._usable),
            ("Method ID", self._method_id),
        ):
            name = QLabel(label)
            name.setObjectName("SectionHeading")
            meta_form.addRow(name, widget)

        self._revoke = QPushButton("Revoke TAP…")
        self._revoke.setEnabled(False)
        self._revoke.clicked.connect(self._start_revoke)

        self._message = QLabel()
        self._message.setWordWrap(True)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addWidget(self._policy)
        layout.addLayout(lookup_row)
        layout.addWidget(self._user_label)
        layout.addWidget(meta_frame)
        layout.addWidget(self._revoke)
        layout.addWidget(self._message)
        layout.addWidget(self._progress)
        layout.addStretch()
        self._refresh_policy_text()

    def bind_graph(self, graph: GraphStateController) -> None:
        if self._controller is not None:
            self._controller.inspect_completed.disconnect(self._on_inspect_completed)
            self._controller.revoke_completed.disconnect(self._on_revoke_completed)
            self._controller.operation_failed.disconnect(self._on_operation_failed)
        self._graph = graph
        self._controller = TapRevokeController(graph.service)
        self._controller.inspect_completed.connect(self._on_inspect_completed)
        self._controller.revoke_completed.connect(self._on_revoke_completed)
        self._controller.operation_failed.connect(self._on_operation_failed)

    def set_graph_policy(
        self,
        *,
        connected: bool,
        tap_readwrite: bool,
        tenant_id: str | None,
    ) -> None:
        self._connected = connected
        self._tap_readwrite = tap_readwrite
        self._tenant_id = tenant_id
        self._refresh_policy_text()
        self._sync_buttons()

    def prefill_upn(self, upn: str) -> None:
        self._upn.setText(upn.strip())

    def _refresh_policy_text(self) -> None:
        if not self._connected:
            self._policy.setText("Connect to Microsoft Graph to revoke a Temporary Access Pass.")
            return
        if not self._tap_readwrite:
            self._policy.setText(
                "This operator session is missing UserAuthMethod-TAP.ReadWrite.All. "
                "Grant the scope and sign in again."
            )
            return
        tenant = self._tenant_id or "—"
        self._policy.setText(
            f"Tenant: {tenant}. Requires Entra administrator privileges. "
            "Revoking a TAP does not delete Teams messages; scheduled cleanup still "
            "runs after TAP expiration unless removed separately."
        )

    def _sync_buttons(self) -> None:
        ready = self._connected and self._tap_readwrite
        busy = self._controller is not None and self._controller.busy
        self._verify.setEnabled(ready and not busy)
        self._upn.setEnabled(ready and not busy)
        self._revoke.setEnabled(
            ready and not busy and self._method is not None and self._user is not None
        )

    def _start_inspect(self) -> None:
        if self._controller is None:
            return
        self._method = None
        self._user = None
        self._clear_metadata()
        self._revoke.setEnabled(False)
        self._set_busy(True, "Loading Temporary Access Pass metadata…")
        try:
            self._controller.inspect_user_upn(self._upn.text())
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _start_revoke(self) -> None:
        if self._controller is None or self._user is None or self._method is None:
            return
        if not TapRevokeConfirmDialog.confirm(
            parent=self,
            user=self._user,
            method=self._method,
        ):
            self._message.setText("Revoke cancelled.")
            return
        self._set_busy(True, "Revoking Temporary Access Pass…")
        try:
            self._controller.revoke(user=self._user, method=self._method)
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _on_inspect_completed(self, payload: object) -> None:
        assert isinstance(payload, TapRevokeInspectPayload)
        self._set_busy(False)
        if payload.result is not None:
            self._message.setText(payload.result.message)
            self._user_label.setText(
                f"User: {payload.user.display_name or '—'} · "
                f"{payload.user.user_principal_name or '—'}"
            )
            self._sync_buttons()
            return
        self._user = payload.user
        self._method = payload.method
        self._user_label.setText(
            f"User: {payload.user.display_name or '—'} · "
            f"{payload.user.user_principal_name or '—'}"
        )
        if payload.method is None:
            self._message.setText("No Temporary Access Pass method exists for this user.")
        else:
            self._apply_metadata(payload.method)
            self._message.setText("Review metadata, then choose Revoke TAP when ready.")
        self._sync_buttons()

    def _on_revoke_completed(self, payload: object) -> None:
        from mono365.ui.tap_revoke_state import TapRevokeExecutePayload

        assert isinstance(payload, TapRevokeExecutePayload)
        self._set_busy(False)
        result = payload.result
        self._message.setText(result.message)
        if result.outcome is TapRevokeOutcome.REVOKED:
            self._method = None
            self._clear_metadata()
            self._revoke.setEnabled(False)
        elif result.outcome is TapRevokeOutcome.NOT_FOUND:
            self._method = None
            self._clear_metadata()
        self._sync_buttons()

    def _on_operation_failed(self, message: str) -> None:
        self._set_busy(False)
        self._message.setText(message)
        self._sync_buttons()

    def _apply_metadata(self, method: TapAuthenticationMethod) -> None:
        self._status.setText(method.status_label())
        self._created.setText(format_datetime_for_display(method.created_at) or "—")
        self._starts.setText(format_datetime_for_display(method.starts_at) or "—")
        self._expires.setText(format_datetime_for_display(method.expires_at) or "—")
        if method.is_usable_once is True:
            self._one_time.setText("Yes")
        elif method.is_usable_once is False:
            self._one_time.setText("No")
        else:
            self._one_time.setText("—")
        if method.is_usable is True:
            self._usable.setText("Yes")
        elif method.is_usable is False:
            self._usable.setText("No")
        else:
            self._usable.setText("—")
        self._method_id.setText(method.method_id)

    def _clear_metadata(self) -> None:
        for widget in (
            self._status,
            self._created,
            self._starts,
            self._expires,
            self._one_time,
            self._usable,
            self._method_id,
        ):
            widget.setText("—")

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        if busy:
            self._progress.show()
            if message:
                self._message.setText(message)
        else:
            self._progress.hide()
        self._sync_buttons()
