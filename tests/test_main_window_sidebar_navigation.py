"""Main window primary sidebar navigation."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _main_window(tmp_path: Path) -> MainWindow:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    return MainWindow(paths, SettingsStore(paths.settings_file))


def _exchange_hub_labels(window: MainWindow) -> tuple[str, ...]:
    hub = window._exchange_view._hub
    return tuple(label.text() for label in hub.findChildren(QLabel))


def test_primary_sidebar_includes_exchange_between_devices_and_tools(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    primary = (
        "home",
        "identities",
        "access",
        "devices",
        "exchange",
        "tools",
    )
    ordered = [key for key in window._navigation_buttons if key in primary]
    assert ordered == list(primary)
    assert "groups" not in window._navigation_buttons
    window.close()


def test_exchange_sidebar_click_shows_hub_card(tmp_path: Path, qapp: QApplication) -> None:
    window = _main_window(tmp_path)
    window._navigation_buttons["exchange"].click()
    assert window._stack.currentWidget() is window._exchange_view
    assert "Shared mailbox permissions" in _exchange_hub_labels(window)
    window.close()


def test_navigate_exchange_command_registered_once(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    matches = tuple(
        command
        for command in window._commands.search()
        if command.command_id == "navigate.exchange"
    )
    assert len(matches) == 1
    assert matches[0].label == "Go to Exchange"
    window._commands.execute("navigate.exchange")
    assert window._stack.currentWidget() is window._exchange_view
    window.close()


def test_exchange_view_registered_once_on_stack(tmp_path: Path, qapp: QApplication) -> None:
    window = _main_window(tmp_path)
    exchange_instances = [
        window._stack.widget(index)
        for index in range(window._stack.count())
        if window._stack.widget(index) is window._exchange_view
    ]
    assert len(exchange_instances) == 1
    assert window._view_indexes["exchange"] == window._stack.indexOf(window._exchange_view)
    window.close()


def test_devices_access_tools_navigation_unchanged(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    for section, view in (
        ("access", window._access_view),
        ("devices", window._devices_view),
        ("tools", window._tools_view),
    ):
        window.navigate_to(section)
        assert window._stack.currentWidget() is view
        assert window._navigation_buttons[section].isChecked()
    window.close()
