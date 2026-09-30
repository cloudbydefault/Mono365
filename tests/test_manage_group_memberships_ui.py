"""Manage group memberships Access UI."""

from __future__ import annotations

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton, QStackedWidget

from mono365.ui.views.access import AccessHubPage, AccessView


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_access_hub_exposes_manage_group_memberships(qapp) -> None:
    hub = AccessHubPage()
    buttons = hub.findChildren(QPushButton)
    labels = [button.text() for button in buttons]
    assert "Open" in labels


def test_access_view_stacks_manage_page(qapp) -> None:
    view = AccessView()
    assert view.manage_group_memberships_view is not None
    view.open_manage_group_memberships()
    stack = view.findChild(QStackedWidget)
    assert stack is not None
    assert stack.currentWidget() is view.manage_group_memberships_view
