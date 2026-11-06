"""Mono365 process bootstrap."""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365 import __version__
from mono365.core.logging import configure_logging
from mono365.core.paths import get_app_paths
from mono365.core.resources import (
    application_png_icon,
    deployment_bootstrap_script,
    exchange_worker_script,
    macos_icns_icon,
)
from mono365.core.tls import configure_native_tls_trust
from mono365.core.settings import AppSettings, SettingsStore
from mono365.resources import configure_application_icon
from mono365.ui.deployment_setup import DeploymentSetupDialog
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import apply_theme

PACKAGING_SMOKE_ENV = "MONO365_PACKAGING_SMOKE"
PACKAGING_SMOKE_RESULT_ENV = "MONO365_SMOKE_RESULT"


def main(arguments: Sequence[str] | None = None) -> int:
    """Initialize runtime services and enter the desktop event loop."""

    configure_native_tls_trust()
    paths = get_app_paths()
    paths.ensure_directories()
    configure_logging(paths.logs)

    application = QApplication(list(arguments) if arguments is not None else sys.argv)
    application.aboutToQuit.connect(
        lambda: QThreadPool.globalInstance().waitForDone(60_000)
    )
    application.setApplicationName("Mono365")
    application.setApplicationVersion(__version__)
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
    if os.environ.get(PACKAGING_SMOKE_ENV) == "1":
        return _run_packaging_smoke(application, window)
    return application.exec()


def _run_packaging_smoke(application: QApplication, window: MainWindow) -> int:
    """Headless packaged-app checks used by the macOS beta build script."""

    window.navigate_to("settings")
    application.setApplicationName("Mono365")
    application.setApplicationVersion(__version__)
    configure_application_icon(application)
    dialog = DeploymentSetupDialog(None)
    bootstrap = deployment_bootstrap_script()
    worker = exchange_worker_script()
    png = application_png_icon()
    icns = macos_icns_icon()
    payload = {
        "version": __version__,
        "application_name": application.applicationName(),
        "icon_configured": not application.windowIcon().isNull(),
        "settings_visible": window._stack.currentWidget() is window._settings_view,
        "deployment_setup": {
            "title": dialog.windowTitle(),
            "check_button": dialog.check_button.text(),
            "configure_button": dialog.configure_button.text(),
            "consent_button": dialog.consent_button.text(),
        },
        "resources": {
            "bootstrap.ps1": str(bootstrap),
            "bootstrap_exists": bootstrap.is_file(),
            "worker.ps1": str(worker),
            "worker_exists": worker.is_file(),
            "mono365.png": str(png),
            "png_exists": png.is_file(),
            "mono365.icns": str(icns),
            "icns_exists": icns.is_file(),
        },
    }
    dialog.close()
    result_path = os.environ.get(PACKAGING_SMOKE_RESULT_ENV)
    text = json.dumps(payload, indent=2) + "\n"
    if result_path:
        Path(result_path).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    application.quit()
    ok = (
        payload["icon_configured"]
        and payload["settings_visible"]
        and payload["resources"]["bootstrap_exists"]
        and payload["resources"]["worker_exists"]
        and payload["resources"]["png_exists"]
        and payload["version"] == __version__
    )
    return 0 if ok else 1
