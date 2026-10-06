"""Bundled application resources (icons and future static assets)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from mono365.core.resources import (
    application_png_icon,
    macos_icns_icon,
    windows_ico_icon,
)


def application_icon_path() -> Path:
    """Runtime Qt icon (PNG)."""

    return application_png_icon()


def macos_bundle_icon_path() -> Path:
    """macOS .app bundle icon (.icns)."""

    return macos_icns_icon()


def windows_executable_icon_path() -> Path:
    """Windows executable/installer icon (.ico)."""

    return windows_ico_icon()


def configure_application_icon(application: QApplication) -> bool:
    """Set the default window icon for the process when the PNG asset exists."""

    icon_path = application_icon_path()
    if not icon_path.is_file():
        return False
    application.setWindowIcon(QIcon(str(icon_path)))
    return not application.windowIcon().isNull()
