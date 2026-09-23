"""Mono365 process bootstrap."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from PyQt6.QtWidgets import QApplication

from mono365.core.logging import configure_logging
from mono365.core.paths import get_app_paths
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import apply_theme


def main(arguments: Sequence[str] | None = None) -> int:
    """Initialize runtime services and enter the desktop event loop."""

    paths = get_app_paths()
    paths.ensure_directories()
    configure_logging(paths.logs)

    application = QApplication(list(arguments) if arguments is not None else sys.argv)
    application.setApplicationName("Mono365")
    application.setOrganizationName("cloudbydefault")
    apply_theme(application)

    window = MainWindow()
    window.show()
    return application.exec()
