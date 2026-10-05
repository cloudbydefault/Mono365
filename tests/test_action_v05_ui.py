import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.actions.definitions import (
    ACTION_CREATE_TAP,
    ACTION_DISABLE_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
)
from mono365.core.paths import AppPaths
from mono365.ui.main_window import MainWindow
from mono365.core.settings import SettingsStore


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_home_launcher_exposes_categories_and_quick_actions(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    home = window._home_view
    assert home.findChild(QPushButton, "") or home.revoke_button.text() == "Revoke user sessions"
    assert home.disable_button is not None
    texts = [home.revoke_button.text(), home.disable_button.text()]
    assert "Revoke user sessions" in texts
    assert "Disable users" in texts
    categories = home.findChildren(QLabel)
    joined = " ".join(label.text() for label in categories)
    assert "Identity" in joined
    assert "Access" in joined
    assert "Devices & Assets" in joined
    assert "Tools" in joined


def test_identity_action_launcher_has_only_v05_active(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    buttons = {button.text(): button for button in window._identities_view.findChildren(QPushButton)}
    assert buttons["Revoke user sessions"].isEnabled()
    assert buttons["Disable users"].isEnabled()
    assert buttons["Reset passwords"].isEnabled()
    assert buttons["Temporary Access Pass"].isEnabled()
    assert buttons["Offboard users"].isEnabled()
    assert not buttons["Delete users"].isEnabled()


def test_command_palette_registers_actions(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    ids = {command.command_id for command in window._commands.search()}
    assert "action.revoke_sessions" in ids
    assert "action.disable_users" in ids
    assert "action.reset_password" in ids
    assert "action.create_tap" in ids
    assert "action.offboard_users" in ids
