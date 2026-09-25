import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QPushButton, QSizePolicy

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.action_workflow import ActionTargetChooserDialog
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import COLORS, apply_theme


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_action_target_chooser_uses_themed_plain_text_input(qapp) -> None:
    apply_theme(qapp)
    dialog = ActionTargetChooserDialog("Revoke user sessions", TargetSelectionStore())
    assert isinstance(dialog._paste, QPlainTextEdit)
    sheet = qapp.styleSheet()
    assert "QTextEdit" in sheet
    assert "QPlainTextEdit" in sheet
    assert COLORS["surface"] in sheet
    assert COLORS["text"] in sheet
    assert COLORS["muted"] in sheet
    assert dialog._paste.minimumHeight() >= 140


def test_action_target_chooser_default_size_and_resizable(qapp) -> None:
    apply_theme(qapp)
    dialog = ActionTargetChooserDialog("Revoke user sessions", TargetSelectionStore())
    assert dialog.minimumWidth() >= 760
    assert dialog.minimumHeight() >= 400
    assert dialog.width() >= 900
    assert dialog.height() >= 500
    assert dialog.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Fixed
    assert dialog.sizePolicy().verticalPolicy() != QSizePolicy.Policy.Fixed


def test_action_target_chooser_placeholder_examples(qapp) -> None:
    apply_theme(qapp)
    dialog = ActionTargetChooserDialog("Disable users", TargetSelectionStore())
    placeholder = dialog._paste.placeholderText()
    assert "user@contoso.com" in placeholder
    assert "Adele Vance" in placeholder
    assert "Jonathan DUTHIL" not in placeholder
    assert "11111111-1111-4111-8111-111111111111" not in placeholder


def test_action_target_chooser_copy_and_controls(qapp) -> None:
    apply_theme(qapp)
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
    assert "Adele Vance" in dialog._paste.placeholderText()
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
