"""Checkpoint D.2: synthetic Teams Adaptive Card confirmation dialog."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.ui.teams_card_test_confirm_dialog import (
    TeamsCardTestConfirmDialog,
    UpnReadonlyDisplay,
)
from mono365.ui.theme import apply_theme
from mono365.ui.teams_integration_state import TeamsIntegrationController
from mono365.ui.teams_tap_share_state import TapShareSendState

SECRET_TAP = "REAL-TAP-MUST-NOT-APPEAR-001"
LONG_UPN = (
    "coworker.with.a.very.long.user.principal.name@subsidiary.contoso.com"
)
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PEER_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    return app


def _assert_upn_viewport_visible(
    display: UpnReadonlyDisplay,
    dialog: TeamsCardTestConfirmDialog,
) -> None:
    assert display.height() >= display.minimum_usable_viewport_height()
    assert display.renders_readable_upn()
    assert display.full_upn_visible_without_scrolling(layout_width=_layout_width(dialog))
    assert display.cursor_rect_in_viewport(0)
    text = display.upn_text()
    assert display.cursor_rect_in_viewport(len(text) - 1)
    assert display.upn_visible_in_dialog_grab(dialog)


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.USERS_READ,
                GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
                GraphCapability.TEAMS_CHAT_READ_BASIC,
            }
        ),
        datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc),
        OperatorIdentity(
            object_id=OPERATOR_ID,
            display_name="Operator Display",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _destination(*, upn: str = "coworker@contoso.com") -> TeamsDestination:
    return TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id=TENANT,
        operator_object_id=OPERATOR_ID,
        label="Verified coworker one-to-one chat",
        verification_summary="verified",
        peer_object_id=PEER_ID,
        peer_user_principal_name=upn,
        peer_display_name="Coworker Display",
    )


def _dialog_text(dialog: TeamsCardTestConfirmDialog) -> str:
    parts: list[str] = [dialog.windowTitle()]
    for label in dialog.findChildren(QLabel):
        parts.append(label.text())
    for display in dialog.findChildren(UpnReadonlyDisplay):
        parts.append(display.upn_text())
    for button in dialog.findChildren(QPushButton):
        parts.append(button.text())
    return "\n".join(parts)


def _show_dialog(dialog: TeamsCardTestConfirmDialog, qapp) -> None:
    dialog.resize(max(dialog.width(), 560), dialog.sizeHint().height())
    dialog.show()
    qapp.processEvents()
    dialog._fit_upn_displays()
    qapp.processEvents()


def _layout_width(dialog: TeamsCardTestConfirmDialog) -> int:
    return max(dialog.width() - 180, 280)


def test_confirm_dialog_shows_operator_and_recipient(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    text = _dialog_text(dialog)
    assert "Operator Display" in text
    assert "operator@contoso.com" in text
    assert "Coworker Display" in text
    assert "coworker@contoso.com" in text
    assert "Verified 1:1 Teams chat" in text
    assert "Synthetic test only" in text
    assert SECRET_TAP not in text
    assert dialog._cancel_button.isDefault()
    assert not dialog._send_button.isDefault()
    dialog.close()


def test_normal_operator_upn_visible_without_scrolling(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    _show_dialog(dialog, qapp)
    display = dialog._operator_upn_field
    assert display.upn_text() == "operator@contoso.com"
    _assert_upn_viewport_visible(display, dialog)
    dialog.close()


def test_normal_recipient_upn_visible_without_scrolling(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    _show_dialog(dialog, qapp)
    display = dialog._recipient_upn_field
    assert display.upn_text() == "coworker@contoso.com"
    _assert_upn_viewport_visible(display, dialog)
    dialog.close()


def test_dialog_grab_shows_both_upn_fields(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    _show_dialog(dialog, qapp)
    assert dialog._operator_upn_field.upn_visible_in_dialog_grab(dialog)
    assert dialog._recipient_upn_field.upn_visible_in_dialog_grab(dialog)
    dialog.close()


def test_blank_upn_baseline_is_not_readable(qapp) -> None:
    field = UpnReadonlyDisplay("")
    field.refit(layout_width=380)
    field.show()
    qapp.processEvents()
    assert field.foreground_text_pixel_difference() < field._minimum_text_pixel_difference()
    assert not field.renders_readable_upn()
    field.close()


def test_normal_upn_renders_on_single_visible_line(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    _show_dialog(dialog, qapp)
    display = dialog._recipient_upn_field
    _assert_upn_viewport_visible(display, dialog)
    assert display.content_fits_without_vertical_scroll()
    dialog.close()


def test_confirm_dialog_long_upn_visible(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(upn=LONG_UPN),
    )
    _show_dialog(dialog, qapp)
    display = dialog._recipient_upn_field
    assert display.upn_text() == LONG_UPN
    layout = display.document().firstBlock().layout()
    assert layout is not None and layout.lineCount() >= 2
    width = _layout_width(dialog)
    assert display.height() >= display.minimum_usable_viewport_height()
    assert display.renders_readable_upn()
    assert display._lines_fit_horizontally_in_viewport(layout_width=width)
    assert display.content_fits_without_vertical_scroll()
    assert display.full_upn_visible_without_scrolling(layout_width=width)
    assert display.upn_visible_in_dialog_grab(dialog)
    assert ".com" in display.upn_text()
    display.scroll_to_text_end()
    qapp.processEvents()
    assert display.end_of_text_visible_in_viewport()
    dialog.close()


EXTREME_UPN = (
    "first.last.middle.segment.with.many.dots."
    "aaaaaaaaaaaaaaaaaaaaaaaa@subdomain."
    "verylongdomainlabel.contoso.com"
)


def test_long_recipient_upn_wraps_and_is_fully_inspectable(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(upn=EXTREME_UPN),
    )
    _show_dialog(dialog, qapp)
    display = dialog._recipient_upn_field
    width = _layout_width(dialog)
    assert display.upn_text() == EXTREME_UPN
    assert display.height() >= display.minimum_usable_viewport_height()
    assert display.renders_readable_upn()
    assert display._lines_fit_horizontally_in_viewport(layout_width=width)
    assert display.upn_visible_in_dialog_grab(dialog)
    assert display.cursor_rect_in_viewport(0)
    assert display.upn_text().endswith(".com")
    display.scroll_to_text_end()
    qapp.processEvents()
    assert display.end_of_text_visible_in_viewport()
    if display.vertical_scroll_available():
        display.scroll_to_text_start()
        qapp.processEvents()
        assert not display.end_of_text_visible_in_viewport()
        display.scroll_to_text_end()
        qapp.processEvents()
        assert display.end_of_text_visible_in_viewport()
    else:
        assert display.full_upn_visible_without_scrolling(layout_width=width)
    dialog.close()


def test_long_upn_dialog_taller_than_normal_layout(qapp) -> None:
    normal = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(upn="coworker@contoso.com"),
    )
    long_upn = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(upn=EXTREME_UPN),
    )
    _show_dialog(normal, qapp)
    _show_dialog(long_upn, qapp)
    normal_width = _layout_width(normal)
    long_width = _layout_width(long_upn)
    assert long_upn._recipient_upn_field.content_height_for_width(
        layout_width=long_width,
    ) >= normal._recipient_upn_field.content_height_for_width(
        layout_width=normal_width,
    )
    assert not normal._recipient_upn_field.vertical_scroll_available()
    assert not long_upn._recipient_upn_field.vertical_scroll_available()
    normal.close()
    long_upn.close()


def test_action_buttons_remain_visible(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(upn=EXTREME_UPN),
    )
    _show_dialog(dialog, qapp)
    assert dialog._send_button.isVisible()
    assert dialog._cancel_button.isVisible()
    assert dialog._send_button.geometry().bottom() <= dialog.height()
    assert dialog._cancel_button.geometry().bottom() <= dialog.height()
    dialog.close()


def test_confirm_cancel_via_button(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    dialog._cancel_button.click()
    qapp.processEvents()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_confirm_escape_rejects(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    dialog.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            int(Qt.Key.Key_Escape),
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_confirm_window_close_rejects(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    dialog.close()
    qapp.processEvents()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_confirm_accept_only_after_send_button(qapp) -> None:
    dialog = TeamsCardTestConfirmDialog(
        session=_session(),
        destination=_destination(),
    )
    dialog._confirm_send()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert not dialog._send_button.isEnabled()
    assert not dialog._cancel_button.isEnabled()
    dialog._confirm_send()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_confirm_static_helper(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        TeamsCardTestConfirmDialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )
    assert not TeamsCardTestConfirmDialog.confirm(
        parent=None,
        session=_session(),
        destination=_destination(),
    )


def test_settings_synthetic_send_requires_confirm_accept(qapp, monkeypatch) -> None:
    from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsIntegrationController(service)
    controller._destination = _destination()
    dialog = TeamsIntegrationTestDialog(controller, _session())
    calls: list[str] = []

    monkeypatch.setattr(
        TeamsCardTestConfirmDialog,
        "confirm",
        staticmethod(lambda **kwargs: False),
    )
    monkeypatch.setattr(
        controller,
        "send_synthetic_adaptive_card_test",
        lambda: calls.append("send"),
    )
    dialog._start_synthetic_card_test()
    assert calls == []
    dialog.close()


def test_settings_synthetic_send_after_confirm(qapp, monkeypatch) -> None:
    from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsIntegrationController(service)
    controller._destination = _destination()
    dialog = TeamsIntegrationTestDialog(controller, _session())
    calls: list[str] = []

    monkeypatch.setattr(
        TeamsCardTestConfirmDialog,
        "confirm",
        staticmethod(lambda **kwargs: True),
    )
    monkeypatch.setattr(
        controller,
        "send_synthetic_adaptive_card_test",
        lambda: calls.append("send"),
    )
    dialog._start_synthetic_card_test()
    assert calls == ["send"]
    dialog.close()


def test_share_dialog_masks_exact_preview_before_confirm(qapp, monkeypatch) -> None:
    from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    expires = datetime(2099, 6, 1, tzinfo=timezone.utc)
    taps = (
        EphemeralCredential(
            operation_id="op",
            target_object_id=PEER_ID,
            target_upn="user@contoso.com",
            target_display_name="User",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SECRET_TAP,
            expires_at=expires,
        ),
    )
    share = TeamsTapShareDialog(taps, service, _session())
    share._controller._set_send_state(TapShareSendState.READY)
    share._controller._destination = _destination()
    share._show_exact_check.setChecked(True)
    share._toggle_exact_preview(True)
    assert SECRET_TAP in share._preview.item(0, 2).text()

    captured: dict[str, bool] = {}

    def fake_confirm(**kwargs) -> bool:
        captured["during"] = SECRET_TAP not in share._preview.item(0, 2).text()
        return False

    monkeypatch.setattr(
        TeamsCardTestConfirmDialog,
        "confirm",
        staticmethod(fake_confirm),
    )
    share._start_synthetic_card_test()
    assert captured.get("during") is True
    assert SECRET_TAP in share._preview.item(0, 2).text()
    share.close()


def test_share_dialog_synthetic_no_send_when_cancelled(qapp, monkeypatch) -> None:
    from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    expires = datetime(2099, 6, 1, tzinfo=timezone.utc)
    taps = (
        EphemeralCredential(
            operation_id="op",
            target_object_id=PEER_ID,
            target_upn="user@contoso.com",
            target_display_name="User",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SECRET_TAP,
            expires_at=expires,
        ),
    )
    share = TeamsTapShareDialog(taps, service, _session())
    share._controller._set_send_state(TapShareSendState.READY)
    share._controller._destination = _destination()
    calls: list[str] = []

    monkeypatch.setattr(
        TeamsCardTestConfirmDialog,
        "confirm",
        staticmethod(lambda **kwargs: False),
    )
    monkeypatch.setattr(
        share._controller,
        "send_synthetic_adaptive_card_test",
        lambda: calls.append("send"),
    )
    share._start_synthetic_card_test()
    assert calls == []
    assert not share._busy
    share.close()


def test_share_dialog_no_duplicate_send_while_busy(qapp, monkeypatch) -> None:
    from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    expires = datetime(2099, 6, 1, tzinfo=timezone.utc)
    taps = (
        EphemeralCredential(
            operation_id="op",
            target_object_id=PEER_ID,
            target_upn="user@contoso.com",
            target_display_name="User",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SECRET_TAP,
            expires_at=expires,
        ),
    )
    share = TeamsTapShareDialog(taps, service, _session())
    share._controller._set_send_state(TapShareSendState.READY)
    share._controller._destination = _destination()
    calls: list[str] = []

    monkeypatch.setattr(
        TeamsCardTestConfirmDialog,
        "confirm",
        staticmethod(lambda **kwargs: True),
    )
    monkeypatch.setattr(
        share._controller,
        "send_synthetic_adaptive_card_test",
        lambda: calls.append("send"),
    )
    share._set_busy(True, "busy")
    share._start_synthetic_card_test()
    assert calls == []
    share.close()
