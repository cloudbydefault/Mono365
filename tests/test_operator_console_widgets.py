"""Operator Console shared widgets, keyboard activation, and shell navigation."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractButton, QApplication, QLabel

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import COLORS
from mono365.ui.views.home import HomeView
from mono365.ui.widgets import (
    ActionCard,
    NavItem,
    PageHeader,
    ResultBanner,
    SelectionChip,
    StatusChip,
    WorkPanel,
    WorkflowStepper,
    icon_registry,
)


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _main_window(tmp_path: Path) -> MainWindow:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    return MainWindow(paths, SettingsStore(paths.settings_file))


def test_action_card_is_native_button_and_activates_from_keyboard(qapp) -> None:
    card = ActionCard(
        "Identity",
        "Users and sign-in operations",
        icon_name="user",
        accent=COLORS["accent"],
    )
    assert isinstance(card, QAbstractButton)
    activated: list[str] = []
    card.clicked.connect(lambda: activated.append("click"))
    card.show()
    card.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(card, Qt.Key.Key_Return)
    QTest.keyClick(card, Qt.Key.Key_Enter)
    QTest.keyClick(card, Qt.Key.Key_Space)
    assert activated == ["click", "click", "click"]
    assert card.title() == "Identity"
    labels = [widget.text() for widget in card.findChildren(QLabel)]
    assert "Open →" in labels
    card.close()


def test_nav_item_keyboard_and_selected_state(qapp) -> None:
    item = NavItem("Home", icon_name="house", icon_color=COLORS["muted"])
    activated: list[bool] = []
    item.clicked.connect(lambda checked=False: activated.append(True))
    item.show()
    item.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(item, Qt.Key.Key_Space)
    item.setChecked(True)
    assert activated
    assert item.isChecked()
    item.close()


def test_status_chip_preserves_full_text_and_elides(qapp) -> None:
    chip = StatusChip("Graph: Connected · admin@example.test", tone="ok", max_width=120)
    chip.show()
    qapp.processEvents()
    assert chip.text() == "Graph: Connected · admin@example.test"
    assert chip.tone() == "ok"
    assert chip.toolTip() == chip.text()
    assert chip._label.text().endswith("…") or chip._label.text() != chip.text()
    chip.set_tone("bad")
    assert chip.tone() == "bad"
    chip.close()


def test_icon_registry_renders_phosphor_subset(qapp) -> None:
    registry = icon_registry()
    pixmap = registry.pixmap("house", COLORS["accent"], 18)
    assert not pixmap.isNull()
    assert pixmap.width() == 18
    assert "house" in registry.names()
    assert "LICENSE" not in registry.names()


def test_page_header_and_deferred_widgets(qapp) -> None:
    header = PageHeader("Home", "Choose an operational action.")
    labels = [widget.text() for widget in header.findChildren(QLabel)]
    assert "Home" in labels
    panel = WorkPanel("Add groups", accent=COLORS["teal"])
    chip = SelectionChip("Allan Deyoung")
    stepper = WorkflowStepper(("Select", "Review", "Confirm"))
    banner = ResultBanner("Verified", "3 memberships added.", tone="ok")
    assert panel.body() is not None
    assert chip.findChildren(QLabel)
    stepper.set_active(1)
    assert banner.findChildren(QLabel)


def test_home_action_cards_emit_navigation_signals(qapp) -> None:
    home = HomeView()
    received: list[str] = []
    home.open_identity_requested.connect(lambda: received.append("identities"))
    home.open_devices_requested.connect(lambda: received.append("devices"))
    cards = home.findChildren(ActionCard)
    assert [card.title() for card in cards] == [
        "Identity",
        "Access",
        "Devices & Assets",
        "Exchange",
        "Tools",
    ]
    home._identity_card.click()
    home._devices_card.click()
    assert received == ["identities", "devices"]
    home.close()


def test_shell_sidebar_and_header_match_operator_console(tmp_path: Path, qapp) -> None:
    window = _main_window(tmp_path)
    labels = [widget.text() for widget in window.findChildren(QLabel)]
    assert "Mono365" in labels
    assert "Operator Console" in labels
    assert "WORKFLOWS" in labels
    assert "OPERATIONS" in labels
    assert isinstance(window._navigation_buttons["home"], NavItem)
    assert isinstance(window._tenant_status, StatusChip)
    assert isinstance(window._graph_status, StatusChip)
    assert isinstance(window._report_status, StatusChip)
    window._navigation_buttons["devices"].click()
    assert window._stack.currentWidget() is window._devices_view
    assert window._navigation_buttons["devices"].isChecked()
    assert not window._navigation_buttons["home"].isChecked()
    window._home_view._identity_card.click()
    assert window._stack.currentWidget() is window._identities_view
    window.close()


def test_home_cards_reflow_at_compact_width(qapp) -> None:
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QResizeEvent

    home = HomeView()
    home.resize(700, 600)
    home.resizeEvent(QResizeEvent(QSize(700, 600), QSize(1200, 800)))
    assert home._columns == 2
    home.resize(1100, 800)
    home.resizeEvent(QResizeEvent(QSize(1100, 800), QSize(700, 600)))
    assert home._columns == 3
    home.close()
