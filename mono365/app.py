"""Mono365 process bootstrap."""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence

from PyQt6.QtWidgets import QApplication

from mono365.core.logging import configure_logging
from mono365.core.paths import get_app_paths
from mono365.core.tls import configure_native_tls_trust
from mono365.core.settings import AppSettings, SettingsStore
from mono365.resources import configure_application_icon
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import apply_theme


def main(arguments: Sequence[str] | None = None) -> int:
    """Initialize runtime services and enter the desktop event loop."""

    configure_native_tls_trust()
    paths = get_app_paths()
    paths.ensure_directories()
    configure_logging(paths.logs)

    application = QApplication(list(arguments) if arguments is not None else sys.argv)
    application.setApplicationName("Mono365")
    application.setOrganizationName("cloudbydefault")
    configure_application_icon(application)
    apply_theme(application)

    settings_store = SettingsStore(paths.settings_file)
    try:
        settings = settings_store.load()
    except RuntimeError:
        logging.getLogger(__name__).exception("Could not load settings; using defaults")
        settings = AppSettings()

    window = MainWindow(paths, settings_store, settings)
    window.show()
    return application.exec()
