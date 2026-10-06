"""Locate bundled Mono365 files in a source checkout or a PyInstaller app."""

from __future__ import annotations

import sys
from pathlib import Path


def package_data_root() -> Path:
    """Directory that contains the `mono365/` data tree."""

    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        return Path(meipass)

    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        candidates = (
            executable.parent / "_internal",
            executable.parent.parent / "Resources",
            executable.parent.parent / "Frameworks",
            executable.parent,
        )
        for candidate in candidates:
            if (candidate / "mono365").exists():
                return candidate
        return executable.parent

    return Path(__file__).resolve().parents[2]


def bundled_resource(*relative_parts: str) -> Path:
    """Return a packaged file path relative to `package_data_root()`."""

    if not relative_parts:
        raise ValueError("bundled_resource requires at least one path part")
    return package_data_root().joinpath(*relative_parts)


def deployment_bootstrap_script() -> Path:
    return bundled_resource("mono365", "deployment", "bootstrap.ps1")


def exchange_worker_script() -> Path:
    return bundled_resource("mono365", "exchange", "worker.ps1")


def application_png_icon() -> Path:
    return bundled_resource("mono365", "resources", "icons", "mono365.png")


def macos_icns_icon() -> Path:
    return bundled_resource("mono365", "resources", "icons", "mono365.icns")


def windows_ico_icon() -> Path:
    return bundled_resource("mono365", "resources", "icons", "mono365.ico")
