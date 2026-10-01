"""Command palette execution and error handling."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialog
from unittest.mock import patch

from mono365.ui.command_palette import CommandPalette
from mono365.ui.commands import Command, CommandRegistry


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _palette_with_command(registry: CommandRegistry) -> CommandPalette:
    palette = CommandPalette(registry)
    palette._refresh()
    return palette


def test_palette_successful_command_accepts(qapp: QApplication) -> None:
    calls: list[str] = []
    registry = CommandRegistry()
    registry.register(
        Command(
            command_id="test.ok",
            label="Do OK",
            handler=lambda: calls.append("ok"),
        )
    )
    palette = _palette_with_command(registry)
    palette._execute_current()
    assert calls == ["ok"]
    assert palette.result() == QDialog.DialogCode.Accepted


def test_palette_handler_exception_does_not_escape_or_accept(
    qapp: QApplication,
) -> None:
    registry = CommandRegistry()

    def boom() -> None:
        raise RuntimeError("boom")

    registry.register(Command(command_id="test.boom", label="Boom", handler=boom))
    palette = _palette_with_command(registry)

    with patch("mono365.ui.command_palette.QMessageBox.warning") as warning:
        palette._execute_current()

    warning.assert_called_once()
    args, _kwargs = warning.call_args
    assert args[1] == "Command failed"
    assert args[2] == "The selected command could not be completed."
    assert palette.result() != QDialog.DialogCode.Accepted
