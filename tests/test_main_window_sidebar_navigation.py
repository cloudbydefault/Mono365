"""Main window primary sidebar navigation."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.main_window import MainWindow
from mono365.ui.qt_labels import escape_ampersand_for_button
from mono365.ui.views.groups import GroupsView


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


def test_devices_sidebar_button_shows_literal_ampersand(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    assert window._section_titles["devices"] == "Devices & Assets"
    assert window._navigation_buttons["devices"].text() == escape_ampersand_for_button(
        "Devices & Assets"
    )
    window.navigate_to("devices")
    assert window._title.text() == "Devices & Assets"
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


def test_navigate_groups_without_sidebar_button(tmp_path: Path, qapp: QApplication) -> None:
    window = _main_window(tmp_path)
    assert "groups" not in window._navigation_buttons
    groups_view = window._stack.widget(window._view_indexes["groups"])
    assert isinstance(groups_view, GroupsView)

    window.navigate_to("groups")

    assert window._stack.currentWidget() is groups_view
    assert window._title.text() == "Groups"
    assert not any(button.isChecked() for button in window._navigation_buttons.values())
    window.close()


def test_all_navigate_commands_execute_without_error(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    navigate_commands = sorted(
        command.command_id
        for command in window._commands.search()
        if command.command_id.startswith("navigate.")
    )
    assert navigate_commands == [
        "navigate.access",
        "navigate.action_center",
        "navigate.activity",
        "navigate.devices",
        "navigate.exchange",
        "navigate.home",
        "navigate.identities",
        "navigate.settings",
        "navigate.tools",
    ]
    for command_id in navigate_commands:
        window._commands.execute(command_id)
        section = command_id.removeprefix("navigate.")
        assert window._stack.currentIndex() == window._view_indexes[section]
        assert window._title.text() == window._section_titles[section]
    window.close()


def test_navigate_to_unknown_section_raises_key_error(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    with pytest.raises(KeyError, match="Unknown section"):
        window.navigate_to("not-a-real-section")
    window.close()


def test_groups_not_exposed_in_command_palette(tmp_path: Path, qapp: QApplication) -> None:
    window = _main_window(tmp_path)
    matches = tuple(
        command
        for command in window._commands.search("groups")
        if command.command_id == "navigate.groups"
    )
    assert matches == ()
    window.close()


def test_hidden_section_title_from_registry_not_buttons(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    window = _main_window(tmp_path)
    assert window._section_titles["groups"] == "Groups"
    window.navigate_to("groups")
    assert window._title.text() == "Groups"
    window.close()
