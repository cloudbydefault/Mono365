"""Confirmation before revoking a Temporary Access Pass."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from mono365.graph.models import LiveUser
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.teams.tap_message import format_datetime_for_display
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry


class TapRevokeConfirmDialog(QDialog):
    def __init__(
        self,
        *,
        user: LiveUser,
        method: TapAuthenticationMethod,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Confirm TAP revoke")
        self.setModal(True)
        self.setMinimumWidth(480)
        self._submitted = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 14)
        outer.setSpacing(12)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(icon_registry().pixmap("key", COLORS["warning"], 28))
        header.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        title = QLabel("Revoke Temporary Access Pass")
        title.setObjectName("SectionHeading")
        subtitle = QLabel(
            "This removes the user's current Temporary Access Pass authentication "
            "method in Microsoft Entra. This cannot be undone."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        text.addWidget(title)
        text.addWidget(subtitle)
        header.addLayout(text, stretch=1)
        outer.addLayout(header)

        identity = QLabel(
            f"<strong>User:</strong> {user.display_name or '—'}<br>"
            f"<strong>UPN:</strong> {user.user_principal_name or '—'}<br>"
            f"<strong>Method ID:</strong> {method.method_id}"
        )
        identity.setWordWrap(True)
        identity.setTextFormat(Qt.TextFormat.RichText)
        outer.addWidget(identity)

        meta = QLabel(
            f"Status: {method.status_label()}<br>"
            f"Created: {format_datetime_for_display(method.created_at) or '—'}<br>"
            f"Starts: {format_datetime_for_display(method.starts_at) or '—'}<br>"
            f"Expires: {format_datetime_for_display(method.expires_at) or '—'}<br>"
            f"One-time: {'Yes' if method.is_usable_once else 'No' if method.is_usable_once is False else '—'}<br>"
            f"Usable: {'Yes' if method.is_usable else 'No' if method.is_usable is False else '—'}"
        )
        meta.setObjectName("Muted")
        meta.setWordWrap(True)
        outer.addWidget(meta)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        revoke = QPushButton("Revoke TAP")
        revoke.setObjectName("PrimaryAction")
        revoke.clicked.connect(self._confirm)
        footer.addWidget(cancel)
        footer.addWidget(revoke)
        outer.addLayout(footer)

    def _confirm(self) -> None:
        if self._submitted:
            return
        self._submitted = True
        self.accept()

    @staticmethod
    def confirm(
        *,
        parent,
        user: LiveUser,
        method: TapAuthenticationMethod,
    ) -> bool:
        dialog = TapRevokeConfirmDialog(user=user, method=method, parent=parent)
        return dialog.exec() == QDialog.DialogCode.Accepted
