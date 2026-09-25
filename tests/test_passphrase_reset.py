import os
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import secrets

from mono365.actions.password_reset_config import (
    PasswordResetMode,
    PasswordResetOptions,
    format_password_reset_preview_summary,
    validate_password_reset_options,
)
from mono365.actions.password_reset_generator import (
    generate_passphrase,
    generate_passwords_for_targets,
)
from mono365.actions.passphrase_wordlist import eff_wordlist, wordlist_size
from mono365.actions.plan import ActionStatus, TargetEligibility
from mono365.ui.password_reset_dialog import PasswordResetOptionsDialog
from tests.test_password_reset_options import (
    SENTINEL,
    _plan_target,
    _preview_reset_plan,
)

ROOT = Path(__file__).resolve().parents[1]
NOTICES = ROOT / "THIRD_PARTY_NOTICES.md"


def test_eff_wordlist_meets_minimum_size() -> None:
    assert wordlist_size() >= 2000


def test_third_party_notices_documents_eff_wordlist() -> None:
    assert NOTICES.is_file()
    text = NOTICES.read_text(encoding="utf-8")
    assert "EFF" in text
    assert "eff_large_wordlist" in text
    assert "CC BY 3.0" in text or "Attribution 3.0" in text
    assert "creativecommons.org/licenses/by/3.0" in text


def test_passphrase_word_count_exact() -> None:
    options = PasswordResetOptions(
        mode=PasswordResetMode.PASSPHRASE,
        passphrase_word_count=5,
        passphrase_numeric_suffix_enabled=False,
    )
    phrase = generate_passphrase(options)
    assert len(phrase.split("-")) == 5


def test_passphrase_separator_respected() -> None:
    options = PasswordResetOptions(
        mode=PasswordResetMode.PASSPHRASE,
        passphrase_separator=".",
        passphrase_numeric_suffix_enabled=False,
    )
    phrase = generate_passphrase(options)
    parts = phrase.split(".")
    assert len(parts) == 6
    assert all(part for part in parts)


def test_passphrase_numeric_suffix_length() -> None:
    options = PasswordResetOptions(
        mode=PasswordResetMode.PASSPHRASE,
        passphrase_numeric_suffix_enabled=True,
        passphrase_numeric_suffix_digits=4,
    )
    phrase = generate_passphrase(options)
    suffix = phrase.rsplit("-", 1)[-1]
    assert len(suffix) == 4
    assert suffix.isdigit()


def test_passphrase_uses_secrets_choice(monkeypatch) -> None:
    words = eff_wordlist()
    calls: list = []

    def track(pool):
        calls.append(pool)
        return words[0]

    monkeypatch.setattr(secrets, "choice", track)
    options = PasswordResetOptions(
        mode=PasswordResetMode.PASSPHRASE,
        passphrase_word_count=5,
        passphrase_numeric_suffix_enabled=False,
    )
    generate_passphrase(options)
    assert len(calls) == 5
    for call in calls:
        assert call is words


def test_two_passphrases_normally_differ() -> None:
    options = PasswordResetOptions(mode=PasswordResetMode.PASSPHRASE)
    first = generate_passphrase(options)
    second = generate_passphrase(options)
    assert first != second


def test_bulk_passphrase_one_per_user() -> None:
    options = PasswordResetOptions(mode=PasswordResetMode.PASSPHRASE)
    passwords = generate_passwords_for_targets(options, target_count=2)
    assert len(passwords) == 2
    assert passwords[0] != passwords[1]


def test_preview_summary_has_no_generated_secret() -> None:
    options = PasswordResetOptions(mode=PasswordResetMode.PASSPHRASE)
    summary = format_password_reset_preview_summary(options)
    sample = generate_passphrase(options)
    assert sample not in summary
    assert "Passphrase" in summary
    assert "Separator: -" in summary
    assert "Numeric suffix: 2 digits" in summary


def test_preview_differs_from_execution_generation(monkeypatch) -> None:
    words = eff_wordlist()
    counter = 0

    def fake_choice(pool):
        nonlocal counter
        counter += 1
        return words[counter % len(words)]

    monkeypatch.setattr(secrets, "choice", fake_choice)
    options = PasswordResetOptions(
        mode=PasswordResetMode.PASSPHRASE,
        passphrase_numeric_suffix_enabled=False,
    )
    preview = generate_passphrase(options)
    final = generate_passwords_for_targets(options, target_count=1)[0]
    assert preview != final


def test_no_passphrase_in_action_plan_or_preview_summary(qapp) -> None:
    from mono365.ui.action_state import ActionFlowController
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    plan = _preview_reset_plan()
    controller._plan = plan.with_status(ActionStatus.PREVIEW_READY)
    options = PasswordResetOptions(mode=PasswordResetMode.PASSPHRASE)
    controller.configure_password_reset(options)
    summary = controller.password_reset_preview_summary
    assert summary is not None
    generated = generate_passphrase(options)
    assert generated not in summary
    plan_repr = repr(controller.plan)
    assert generated not in plan_repr
    assert SENTINEL not in plan_repr


def test_build_password_reset_secrets_after_configure(qapp) -> None:
    from mono365.ui.action_state import ActionFlowController
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    plan = _preview_reset_plan()
    controller._plan = plan.with_status(ActionStatus.PREVIEW_READY)
    controller.configure_password_reset(
        PasswordResetOptions(mode=PasswordResetMode.PASSPHRASE)
    )
    mapping = controller._build_password_reset_secrets(plan)
    assert len(mapping) == 1
    secret = next(iter(mapping.values()))
    assert secret
    assert secret not in (controller.password_reset_preview_summary or "")


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_password_reset_dialog_passphrase_mode_stack(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    dialog._mode_passphrase.setChecked(True)
    dialog._update_mode_stack()
    assert dialog._mode_stack.currentWidget() is dialog._passphrase_page
    assert dialog._mode_stack.currentWidget() is not dialog._strong_page
    assert dialog._mode_stack.currentWidget() is not dialog._manual_page


def test_password_reset_dialog_passphrase_defaults(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    dialog._mode_passphrase.setChecked(True)
    assert dialog._passphrase_words.value() == 6
    assert dialog._passphrase_words.minimum() == 5
    assert dialog._passphrase_words.maximum() == 8
    assert dialog._sep_dash.isChecked()
    assert dialog._suffix_enabled.isChecked()
    assert dialog._suffix_digits.value() == 2


def test_password_reset_dialog_passphrase_preview_scrubbed_on_close(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    dialog._mode_passphrase.setChecked(True)
    dialog._passphrase_example.setText(SENTINEL)
    dialog.reject()
    assert dialog._passphrase_example.text() == ""


def test_password_reset_dialog_passphrase_enabled(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    assert dialog._mode_passphrase.isEnabled()
