import os
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.ui.credential_result import (
    CredentialCreatedDialog,
    copy_bulk_to_clipboard,
    format_credentials_for_clipboard,
    secret_digest,
    _clear_clipboard_if_digest_matches,
    _schedule_clipboard_clear,
    callable_retains_string,
)

SENTINEL_A = "SECRET_ALPHA_12345"
SENTINEL_B = "SECRET_BETA_67890"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _credential(secret: str, name: str, upn: str) -> EphemeralCredential:
    return EphemeralCredential(
        operation_id="op-1",
        target_object_id=TARGET,
        target_upn=upn,
        target_display_name=name,
        kind=EphemeralCredentialKind.PASSWORD,
        secret_value=secret,
    )


def test_copy_all_hidden_for_single_credential(qapp) -> None:
    dialog = CredentialCreatedDialog((_credential(SENTINEL_A, "Alex", "alex@example.test"),))
    assert dialog.copy_all_button() is None


def test_copy_all_visible_for_two_credentials(qapp) -> None:
    dialog = CredentialCreatedDialog(
        (
            _credential(SENTINEL_A, "Alex Wilber", "AlexW@example.com"),
            _credential(SENTINEL_B, "Allan Deyoung", "AllanD@example.com"),
        )
    )
    button = dialog.copy_all_button()
    assert button is not None
    assert button.text() == "Copy all credentials"
    assert button.isEnabled()


def test_format_credentials_tab_separated() -> None:
    text = format_credentials_for_clipboard(
        [
            ("Alex Wilber", "AlexW@example.com", SENTINEL_A),
            ("Allan Deyoung", "AllanD@example.com", SENTINEL_B),
        ]
    )
    lines = text.splitlines()
    assert len(lines) == 2
    assert lines[0] == f"Alex Wilber\tAlexW@example.com\t{SENTINEL_A}"
    assert lines[1] == f"Allan Deyoung\tAllanD@example.com\t{SENTINEL_B}"


def test_copy_all_requires_confirmation_before_clipboard(qapp, monkeypatch) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    clipboard.clear()
    dialog = CredentialCreatedDialog(
        (
            _credential(SENTINEL_A, "Alex", "a@example.test"),
            _credential(SENTINEL_B, "Allan", "b@example.test"),
        )
    )
    handler = dialog.copy_all_handler()
    assert handler is not None

    def cancel_exec(_self):
        return 0

    monkeypatch.setattr(QMessageBox, "exec", cancel_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda _self: None)
    handler()
    assert clipboard.text() == ""


def test_copy_all_places_both_credentials_on_clipboard(qapp, monkeypatch) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    clipboard.clear()
    dialog = CredentialCreatedDialog(
        (
            _credential(SENTINEL_A, "Alex", "a@example.test"),
            _credential(SENTINEL_B, "Allan", "b@example.test"),
        )
    )
    handler = dialog.copy_all_handler()
    assert handler is not None
    copy_button = MagicMock()
    copy_button.text.return_value = "Copy credentials"

    monkeypatch.setattr(QMessageBox, "exec", lambda _self: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda _self: copy_button)
    handler()
    assert SENTINEL_A in clipboard.text()
    assert SENTINEL_B in clipboard.text()


def test_bulk_clipboard_clear_when_unchanged(qapp) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    bulk = format_credentials_for_clipboard(
        [("A", "a@t", SENTINEL_A), ("B", "b@t", SENTINEL_B)]
    )
    copy_bulk_to_clipboard(bulk, schedule_clear=lambda _text: None)
    assert clipboard.text() == bulk
    _clear_clipboard_if_digest_matches(secret_digest(bulk))
    assert clipboard.text() == ""


def test_bulk_clipboard_clear_skips_when_changed(qapp) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    bulk = format_credentials_for_clipboard([("A", "a@t", SENTINEL_A)])
    clipboard.setText(bulk)
    clipboard.setText("other data")
    _clear_clipboard_if_digest_matches(secret_digest(bulk))
    assert clipboard.text() == "other data"


def test_bulk_clipboard_timer_retains_digest_not_plaintext(qapp, monkeypatch) -> None:
    callbacks: list = []
    bulk = format_credentials_for_clipboard(
        [("A", "a@t", SENTINEL_A), ("B", "b@t", SENTINEL_B)]
    )

    def capture(_ms, callback) -> None:
        callbacks.append(callback)

    monkeypatch.setattr(QTimer, "singleShot", capture)
    _schedule_clipboard_clear(bulk)
    assert callbacks
    closure_repr = repr(callbacks[0].__closure__)
    assert SENTINEL_A not in closure_repr
    assert SENTINEL_B not in closure_repr


def test_copy_all_discard_disconnects_handler(qapp) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    dialog = CredentialCreatedDialog(
        (
            _credential(SENTINEL_A, "Alex", "a@example.test"),
            _credential(SENTINEL_B, "Allan", "b@example.test"),
        )
    )
    handler = dialog.copy_all_handler()
    assert handler is not None
    assert not callable_retains_string(handler, SENTINEL_A)
    dialog.accept()
    assert dialog.copy_all_handler() is None
    button = dialog.copy_all_button()
    assert button is None


def test_secrets_not_recoverable_after_discard(qapp) -> None:
    dialog = CredentialCreatedDialog(
        (
            _credential(SENTINEL_A, "Alex", "a@example.test"),
            _credential(SENTINEL_B, "Allan", "b@example.test"),
        )
    )
    assert SENTINEL_A in dialog.credential_text_at(0)
    dialog.accept()
    assert dialog.credential_text_at(0) == ""
    assert dialog.credential_text_at(1) == ""
    assert SENTINEL_A not in dialog._bulk_clipboard_text()
