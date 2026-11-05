"""One-time credential presentation dialog."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from datetime import datetime

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.session import GraphSessionService
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_message import shareable_tap_credentials
from mono365.ui.table_column_layout import attach_table_column_layout, uniform_data_columns

_CLIPBOARD_CLEAR_MS = 60_000


class CredentialCreatedDialog(QDialog):
    def __init__(
        self,
        credentials: tuple[EphemeralCredential, ...],
        parent=None,
        *,
        graph_session_service: GraphSessionService | None = None,
        cleanup_store: TapMessageCleanupStore | None = None,
        cleanup_notifier: object | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Credential created")
        self.resize(960, 460)
        self._graph_session_service = graph_session_service
        self._cleanup_store = cleanup_store
        self._cleanup_notifier = cleanup_notifier
        self._shareable_taps = shareable_tap_credentials(credentials)
        self._secret_items: list[QTableWidgetItem] = []
        self._copy_connections: list[tuple[QPushButton, Callable[..., None]]] = []
        self._copy_all_button: QPushButton | None = None
        self._copy_all_handler: Callable[..., None] | None = None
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
        attach_table_column_layout(
            self._table,
            settings_key="dialogs.credential_result.table",
            columns=uniform_data_columns(6, default_width=120),
        )
        layout.addWidget(self._table, 1)
        button_row = QHBoxLayout()
        if len(credentials) >= 2:
            self._copy_all_button = QPushButton("Copy all credentials")
            self._copy_all_handler = self._make_copy_all_handler()
            self._copy_all_button.clicked.connect(self._copy_all_handler)
            button_row.addWidget(self._copy_all_button)
        button_row.addStretch(1)
        if self._shareable_taps and graph_session_service is not None:
            share_button = QPushButton("Share via Teams")
            share_button.clicked.connect(self._open_teams_share)
            button_row.addWidget(share_button)
        close_button = QPushButton("Close and discard")
        close_button.clicked.connect(self.accept)
        button_row.addWidget(close_button)
        layout.addLayout(button_row)

    def _open_teams_share(self) -> None:
        service = self._graph_session_service
        session = service.session if service is not None else None
        if service is None or session is None or not self._shareable_taps:
            return
        from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog

        dialog = TeamsTapShareDialog(
            self._shareable_taps,
            service,
            session,
            parent=self,
            cleanup_store=self._cleanup_store,
            cleanup_notifier=self._cleanup_notifier,
        )
        dialog.exec()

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

    def copy_all_button(self) -> QPushButton | None:
        return self._copy_all_button

    def copy_all_handler(self) -> Callable[..., None] | None:
        return self._copy_all_handler

    def _make_copy_all_handler(self) -> Callable[..., None]:
        def handler(*_args: object) -> None:
            count = self._table.rowCount()
            if count < 2:
                return
            message = QMessageBox(self)
            message.setIcon(QMessageBox.Icon.Warning)
            message.setWindowTitle("Copy credentials")
            message.setText(f"Copy {count} credentials to the clipboard?")
            message.setInformativeText(
                "The clipboard may be readable by other applications. Mono365 will "
                "attempt to clear it after 60 seconds if it has not changed."
            )
            cancel = message.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            copy = message.addButton(
                "Copy credentials",
                QMessageBox.ButtonRole.AcceptRole,
            )
            message.exec()
            clicked = message.clickedButton()
            if clicked is None or clicked.text() != "Copy credentials":
                return
            bulk = self._bulk_clipboard_text()
            if bulk:
                copy_bulk_to_clipboard(bulk)

        return handler

    def _bulk_clipboard_text(self) -> str:
        rows: list[tuple[str, str, str]] = []
        for row in range(self._table.rowCount()):
            name_item = self._table.item(row, 0)
            upn_item = self._table.item(row, 1)
            secret_item = self._table.item(row, 3)
            if secret_item is None or not secret_item.text():
                continue
            rows.append(
                (
                    name_item.text() if name_item else "—",
                    upn_item.text() if upn_item else "—",
                    secret_item.text(),
                )
            )
        return format_credentials_for_clipboard(rows)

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
        if self._copy_all_button is not None and self._copy_all_handler is not None:
            try:
                self._copy_all_button.clicked.disconnect(self._copy_all_handler)
            except TypeError:
                pass
        self._copy_all_button = None
        self._copy_all_handler = None
        for item in self._secret_items:
            item.setText("")
        self._secret_items.clear()


def format_credentials_for_clipboard(
    rows: Iterable[tuple[str, str, str]],
) -> str:
    return "\n".join(f"{name}\t{upn}\t{secret}" for name, upn, secret in rows)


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


def copy_bulk_to_clipboard(
    text: str,
    *,
    schedule_clear: Callable[[str], None] | None = None,
) -> None:
    clipboard = QGuiApplication.clipboard()
    if clipboard is None:
        return
    clipboard.setText(text)
    scheduler = schedule_clear or _schedule_clipboard_clear
    scheduler(text)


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
