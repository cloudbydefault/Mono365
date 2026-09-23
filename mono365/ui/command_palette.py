"""Searchable command palette presentation."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.commands import Command, CommandRegistry


class CommandPalette(QDialog):
    """Generic palette backed entirely by a command registry."""

    def __init__(self, registry: CommandRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._registry = registry
        self._visible_commands: tuple[Command, ...] = ()

        self.setWindowTitle("Command palette")
        self.setModal(True)
        self.resize(520, 360)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search commands…")
        self.command_list = QListWidget()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.search_input)
        layout.addWidget(self.command_list)

        self.search_input.textChanged.connect(self._refresh)
        self.search_input.returnPressed.connect(self._execute_current)
        self.command_list.itemActivated.connect(lambda _item: self._execute_current())
        self._refresh()

    def open(self) -> None:
        self.search_input.clear()
        self._refresh()
        super().open()
        self.search_input.setFocus()

    def _refresh(self) -> None:
        self._visible_commands = self._registry.search(self.search_input.text())
        self.command_list.clear()
        for command in self._visible_commands:
            item = QListWidgetItem(command.label)
            item.setData(Qt.ItemDataRole.UserRole, command.command_id)
            self.command_list.addItem(item)
        if self.command_list.count():
            self.command_list.setCurrentRow(0)

    def _execute_current(self) -> None:
        item = self.command_list.currentItem()
        if item is None:
            return
        self._registry.execute(str(item.data(Qt.ItemDataRole.UserRole)))
        self.accept()
