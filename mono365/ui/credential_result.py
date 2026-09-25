"""One-time credential presentation dialog."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime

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
    QWidget,
)

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind

_CLIPBOARD_CLEAR_MS = 60_000


class CredentialCreatedDialog(QDialog):
    def __init__(
        self,
        credentials: tuple[EphemeralCredential, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Credential created")
        self.resize(960, 460)
        self._secret_items: list[QTableWidgetItem] = []
        self._copy_connections: list[tuple[QPushButton, Callable[..., None]]] = []
        self._scrubbed = False
        layout = QVBoxLayout(self)
        self._warning = QLabel(
            "This credential is shown once and is not stored by Mono365."
        )
        layout.addWidget(self._warning)
        self._table = QTableWidget(len(credentials), 6)
        self._table.setHorizontalHeaderLabels(
            ("Name", "UPN", "Type", "Credential", "Details", "Copy")
        )
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setStretchLastSection(True)
        for row, item in enumerate(credentials):
            self._table.setItem(row, 0, QTableWidgetItem(item.target_display_name or "—"))
            self._table.setItem(row, 1, QTableWidgetItem(item.target_upn or "—"))
            type_label = (
                "Temporary password"
                if item.kind is EphemeralCredentialKind.PASSWORD
                else "Temporary Access Pass"
            )
            self._table.setItem(row, 2, QTableWidgetItem(type_label))
            secret_item = QTableWidgetItem(item.secret_value)
            self._secret_items.append(secret_item)
            self._table.setItem(row, 3, secret_item)
            self._table.setItem(row, 4, QTableWidgetItem(_details_text(item)))
            copy_button = QPushButton("Copy")
            handler = _make_copy_handler(secret_item)
            copy_button.clicked.connect(handler)
            self._copy_connections.append((copy_button, handler))
            self._table.setCellWidget(row, 5, _wrap_button(copy_button))
        layout.addWidget(self._table, 1)
        close_button = QPushButton("Close and discard")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button)

    def accept(self) -> None:
        self._scrub_secrets()
        super().accept()

    def reject(self) -> None:
        self._scrub_secrets()
        super().reject()

    def done(self, result: int) -> None:
        self._scrub_secrets()
        super().done(result)

    def credential_text_at(self, row: int) -> str:
        item = self._table.item(row, 3)
        return item.text() if item is not None else ""

    def copy_button_at(self, row: int) -> QPushButton | None:
        wrapper = self._table.cellWidget(row, 5)
        if wrapper is None:
            return None
        buttons = wrapper.findChildren(QPushButton)
        return buttons[0] if buttons else None

    def copy_handlers(self) -> tuple[Callable[..., None], ...]:
        return tuple(handler for _, handler in self._copy_connections)

    def _scrub_secrets(self) -> None:
        if self._scrubbed:
            return
        self._scrubbed = True
        for button, handler in self._copy_connections:
            try:
                button.clicked.disconnect(handler)
            except TypeError:
                pass
        self._copy_connections.clear()
        for item in self._secret_items:
            item.setText("")
        self._secret_items.clear()


def _make_copy_handler(secret_item: QTableWidgetItem) -> Callable[..., None]:
    def handler(*_args: object) -> None:
        value = secret_item.text()
        if value:
            copy_secret_to_clipboard(value)

    return handler


def _details_text(item: EphemeralCredential) -> str:
    if item.kind is EphemeralCredentialKind.PASSWORD:
        parts: list[str] = []
        if item.status_note:
            parts.append(item.status_note)
        return " · ".join(parts) if parts else "—"
    parts = []
    if item.starts_at is not None:
        parts.append(f"Valid from {_format_dt(item.starts_at)}")
    if item.lifetime_minutes is not None:
        parts.append(f"Lifetime: {item.lifetime_minutes} min")
    if item.is_usable_once is not None:
        parts.append(f"One-time: {'Yes' if item.is_usable_once else 'No'}")
    if item.status_note:
        parts.append(item.status_note)
    return " · ".join(parts) if parts else "—"


def _format_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC")


def _wrap_button(button: QPushButton) -> QWidget:
    wrapper = QWidget()
    row = QHBoxLayout(wrapper)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(button)
    return wrapper


def secret_digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def copy_secret_to_clipboard(
    secret: str,
    *,
    schedule_clear: Callable[[str], None] | None = None,
) -> None:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return
    clipboard.setText(secret)
    scheduler = schedule_clear or _schedule_clipboard_clear
    scheduler(secret)


def _schedule_clipboard_clear(secret: str) -> None:
    digest = secret_digest(secret)
    QTimer.singleShot(_CLIPBOARD_CLEAR_MS, lambda: _clear_clipboard_if_digest_matches(digest))


def _clear_clipboard_if_digest_matches(expected_digest: str) -> None:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return
    current = clipboard.text()
    if secret_digest(current) == expected_digest:
        clipboard.clear()


def callable_retains_string(callback: Callable[..., None], value: str) -> bool:
    """Return True if a bound handler still references the given string."""
    if getattr(callback, "__defaults__", None):
        for default in callback.__defaults__ or ():
            if default == value:
                return True
    closure = getattr(callback, "__closure__", None)
    if closure:
        for cell in closure:
            try:
                if cell.cell_contents == value:
                    return True
            except ValueError:
                continue
    return False
