"""One-time credential presentation dialog."""

from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind


class CredentialCreatedDialog(QDialog):
    def __init__(
        self,
        credentials: tuple[EphemeralCredential, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Credential created")
        self.resize(900, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "This credential is shown once and is not stored by Mono365."
            )
        )
        table = QTableWidget(len(credentials), 5)
        table.setHorizontalHeaderLabels(
            ("Name", "UPN", "Type", "Credential", "Copy")
        )
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        for row, item in enumerate(credentials):
            table.setItem(row, 0, QTableWidgetItem(item.target_display_name or "—"))
            table.setItem(row, 1, QTableWidgetItem(item.target_upn or "—"))
            type_label = (
                "Temporary password"
                if item.kind is EphemeralCredentialKind.PASSWORD
                else "Temporary Access Pass"
            )
            table.setItem(row, 2, QTableWidgetItem(type_label))
            table.setItem(row, 3, QTableWidgetItem(item.secret_value))
            copy_button = QPushButton("Copy")
            copy_button.clicked.connect(
                lambda checked=False, secret=item.secret_value: _copy_secret(secret)
            )
            table.setCellWidget(row, 4, _wrap_button(copy_button))
        layout.addWidget(table, 1)
        close_button = QPushButton("Close and discard")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button)


def _wrap_button(button: QPushButton):
    from PyQt6.QtWidgets import QWidget

    wrapper = QWidget()
    row = QHBoxLayout(wrapper)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(button)
    return wrapper


def _copy_secret(secret: str) -> None:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return
    clipboard.setText(secret)
    QTimer.singleShot(60_000, lambda: _clear_if_unchanged(secret))


def _clear_if_unchanged(secret: str) -> None:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return
    if clipboard.text() == secret:
        clipboard.clear()
