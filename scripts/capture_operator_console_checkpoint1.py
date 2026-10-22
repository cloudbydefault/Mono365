#!/usr/bin/env python3
"""Capture genuine PyQt6 screenshots of Home and Devices at two window sizes."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.resources import configure_application_icon
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import apply_theme

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "operator-console-checkpoint-1"
SIZES = ((1440, 900), (1050, 700))
PAGES = (("home", "home"), ("devices", "devices"))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    application = QApplication.instance() or QApplication(sys.argv)
    application.setApplicationName("Mono365")
    configure_application_icon(application)
    apply_theme(application)

    with tempfile.TemporaryDirectory() as tmp:
        paths = AppPaths(Path(tmp) / "app")
        paths.ensure_directories()
        window = MainWindow(paths, SettingsStore(paths.settings_file))
        window.show()
        application.processEvents()

        platform = application.platformName()
        (OUT / "capture-platform.txt").write_text(f"{platform}\n", encoding="utf-8")

        for width, height in SIZES:
            window.resize(width, height)
            application.processEvents()
            for section, filename in PAGES:
                window.navigate_to(section)
                application.processEvents()
                focused = application.focusWidget()
                if focused is not None and focused.objectName() != "NavigationButton":
                    focused.clearFocus()
                    application.processEvents()
                pixmap = window.grab()
                target = OUT / f"{filename}-{width}x{height}.png"
                pixmap.save(str(target), "PNG")
                print(f"{target.name} {pixmap.width()}x{pixmap.height()} platform={platform}")

        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
