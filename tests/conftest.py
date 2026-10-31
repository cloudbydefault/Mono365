"""Shared pytest fixtures."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.ui.theme import apply_theme


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    apply_theme(application)
    return application


@pytest.fixture(autouse=True)
def _flush_qt_events(qapp: QApplication):
    yield
    qapp.processEvents()
