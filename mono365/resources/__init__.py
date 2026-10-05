"""Bundled application resources (icons and future static assets)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

_PACKAGE_ROOT = Path(__file__).resolve().parent
_ICONS_DIR = _PACKAGE_ROOT / "icons"


def application_icon_path() -> Path:
    """Runtime Qt icon (PNG)."""

    return _ICONS_DIR / "mono365.png"


def macos_bundle_icon_path() -> Path:
    """Future macOS .app bundle icon (.icns)."""

    return _ICONS_DIR / "mono365.icns"


def windows_executable_icon_path() -> Path:
    """Future Windows executable/installer icon (.ico)."""

    return _ICONS_DIR / "mono365.ico"


def configure_application_icon(application: QApplication) -> bool:
    """Set the default window icon for the process when the PNG asset exists."""

    icon_path = application_icon_path()
    if not icon_path.is_file():
        return False
    application.setWindowIcon(QIcon(str(icon_path)))
    return not application.windowIcon().isNull()
