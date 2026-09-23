"""Application shell and navigation composition root."""

from __future__ import annotations

import sys
from collections.abc import Callable

from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.command_palette import CommandPalette
from mono365.ui.commands import Command, CommandRegistry
from mono365.ui.views.access import AccessView
from mono365.ui.views.action_center import ActionCenterView
from mono365.ui.views.activity import ActivityView
from mono365.ui.views.devices import DevicesView
from mono365.ui.views.exchange import ExchangeView
from mono365.ui.views.groups import GroupsView
from mono365.ui.views.home import HomeView
from mono365.ui.views.identities import IdentitiesView
from mono365.ui.views.settings import SettingsView


class MainWindow(QMainWindow):
    """Thin shell that coordinates independent section views."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Mono365")
        self.setMinimumSize(1050, 700)
        self.resize(1220, 780)

        self._stack = QStackedWidget()
        self._title = QLabel()
        self._title.setObjectName("PageTitle")
        self._navigation_buttons: dict[str, QPushButton] = {}
        self._view_indexes: dict[str, int] = {}
        self._commands = CommandRegistry()

        root = QWidget()
        root.setObjectName("AppRoot")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_sidebar())
        root_layout.addWidget(self._build_content(), 1)
        self.setCentralWidget(root)

        self._palette = CommandPalette(self._commands, self)
        shortcut_sequence = "Meta+K" if sys.platform == "darwin" else "Ctrl+K"
        self._palette_shortcut = QShortcut(QKeySequence(shortcut_sequence), self)
        self._palette_shortcut.activated.connect(self._palette.open)

        self.navigate_to("home")

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(214)

        brand = QLabel("Mono365")
        brand.setObjectName("Brand")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 20, 14, 16)
        layout.setSpacing(3)
        layout.addWidget(brand)
        layout.addSpacing(20)

        primary = (
            ("home", "Home", HomeView),
            ("identities", "Identities", IdentitiesView),
            ("groups", "Groups", GroupsView),
            ("devices", "Devices", DevicesView),
            ("access", "Access", AccessView),
            ("exchange", "Exchange", ExchangeView),
        )
        secondary = (
            ("action_center", "Action Center", ActionCenterView),
            ("activity", "Activity", ActivityView),
            ("settings", "Settings", SettingsView),
        )

        for key, label, factory in primary:
            layout.addWidget(self._add_section(key, label, factory))

        separator = QFrame()
        separator.setObjectName("NavSeparator")
        separator.setFrameShape(QFrame.Shape.HLine)
        layout.addSpacing(8)
        layout.addWidget(separator)
        layout.addSpacing(8)

        for key, label, factory in secondary:
            layout.addWidget(self._add_section(key, label, factory))

        layout.addStretch()
        version = QLabel("Foundation v0.1")
        version.setObjectName("Muted")
        layout.addWidget(version)
        return sidebar

    def _add_section(
        self,
        key: str,
        label: str,
        factory: Callable[[], QWidget],
    ) -> QPushButton:
        index = self._stack.addWidget(factory())
        self._view_indexes[key] = index

        button = QPushButton(label)
        button.setObjectName("NavigationButton")
        button.setCheckable(True)
        button.clicked.connect(lambda _checked=False, section=key: self.navigate_to(section))
        self._navigation_buttons[key] = button

        self._commands.register(
            Command(
                command_id=f"navigate.{key}",
                label=f"Go to {label}",
                handler=lambda section=key: self.navigate_to(section),
                keywords=("navigation", label),
            )
        )
        return button

    def _build_content(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(self._stack, 1)
        return content

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(72)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(26, 0, 24, 0)
        layout.setSpacing(18)
        layout.addWidget(self._title)
        layout.addStretch()

        for text in (
            "Tenant: No tenant connected",
            "Graph: Disconnected",
            "Reports: Not configured",
        ):
            status = QLabel(text)
            status.setObjectName("StatusText")
            layout.addWidget(status)

        palette_button = QPushButton("⌘K" if sys.platform == "darwin" else "Ctrl+K")
        palette_button.setToolTip("Open command palette")
        palette_button.clicked.connect(self._open_palette)
        layout.addWidget(palette_button)
        return header

    def _open_palette(self, _checked: bool = False) -> None:
        self._palette.open()

    def navigate_to(self, section: str) -> None:
        if section not in self._view_indexes:
            raise KeyError(f"Unknown section: {section}")

        self._stack.setCurrentIndex(self._view_indexes[section])
        for key, button in self._navigation_buttons.items():
            button.setChecked(key == section)
        self._title.setText(self._navigation_buttons[section].text())
