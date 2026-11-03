"""Themed confirmation before enabling Teams TAP sharing in Settings."""

from __future__ import annotations

import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

from mono365.ui.teams_tap_sharing_enable_confirm_dialog import (
    TeamsTapSharingEnableConfirmDialog,
)

TENANT = "11111111-1111-4111-8111-111111111111"
ORG = "Contoso Ltd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _dialog_text(dialog: TeamsTapSharingEnableConfirmDialog) -> str:
    parts: list[str] = [dialog.windowTitle()]
    for label in dialog.findChildren(QLabel):
        parts.append(label.text())
    for button in dialog.findChildren(QPushButton):
        parts.append(button.text())
    return "\n".join(parts)


def _dialog(
    *,
    tenant_id: str = TENANT,
    organization_name: str = ORG,
) -> TeamsTapSharingEnableConfirmDialog:
    return TeamsTapSharingEnableConfirmDialog(
        tenant_id=tenant_id,
        organization_name=organization_name,
    )


def test_enable_confirm_dialog_shows_tenant_and_organization(qapp) -> None:
    dialog = _dialog()
    text = _dialog_text(dialog)
    assert dialog.windowTitle() == "Enable Teams TAP sharing"
    assert "Temporary Access Pass sharing authorization" in text
    assert (
        "Real Temporary Access Pass credentials may be sent through Microsoft Teams"
        in text
    )
    assert TENANT in text
    assert ORG in text
    assert "Security approval" in text
    assert "Enable sharing" in text
    assert "Cancel" in text
    assert dialog._tenant_value.text() == TENANT
    assert dialog._organization_value.text() == ORG
    dialog.close()


def test_enable_confirm_accept(qapp) -> None:
    dialog = _dialog()
    dialog._enable_button.click()
    qapp.processEvents()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_enable_confirm_cancel_rejects(qapp) -> None:
    dialog = _dialog()
    dialog._cancel_button.click()
    qapp.processEvents()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_enable_confirm_escape_rejects(qapp) -> None:
    dialog = _dialog()
    dialog.show()
    qapp.processEvents()
    dialog.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Escape,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_enable_confirm_close_rejects(qapp) -> None:
    dialog = _dialog()
    dialog.show()
    qapp.processEvents()
    dialog.close()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_enable_confirm_wrapper_returns_true_when_accepted(qapp) -> None:
    with patch.object(
        TeamsTapSharingEnableConfirmDialog,
        "exec",
        return_value=QDialog.DialogCode.Accepted,
    ):
        assert TeamsTapSharingEnableConfirmDialog.confirm(
            parent=None,
            tenant_id=TENANT,
            organization_name=ORG,
        )


def test_enable_confirm_wrapper_returns_false_when_rejected(qapp) -> None:
    with patch.object(
        TeamsTapSharingEnableConfirmDialog,
        "exec",
        return_value=QDialog.DialogCode.Rejected,
    ):
        assert not TeamsTapSharingEnableConfirmDialog.confirm(
            parent=None,
            tenant_id=TENANT,
            organization_name=ORG,
        )
