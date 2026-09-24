import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.action_workflow import ActionTargetChooserDialog
from mono365.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_action_target_chooser_copy_and_controls(qapp) -> None:
    dialog = ActionTargetChooserDialog("Revoke user sessions", TargetSelectionStore())
    intro = next(
        label.text()
        for label in dialog.findChildren(QLabel)
        if "UPN" in label.text()
    )
    assert "UPN" in intro
    assert "email" in intro
    assert "Entra object ID" in intro
    assert "exact display name" in intro
    assert "live Microsoft Graph" in intro
    assert "Jonathan DUTHIL" in dialog._paste.placeholderText()
    assert "user@contoso.com" in dialog._paste.placeholderText()
    resolve_button = next(
        button
        for button in dialog.findChildren(QPushButton)
        if button.text() == "Resolve users"
    )
    assert resolve_button is not None


def test_identity_snapshot_paste_button_label(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    buttons = {button.text() for button in window._identities_view.findChildren(QPushButton)}
    assert "Paste UPNs to Targets" in buttons
