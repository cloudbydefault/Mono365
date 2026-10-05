"""Mono365 application branding resources."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.resources import (
    application_icon_path,
    configure_application_icon,
    macos_bundle_icon_path,
    windows_executable_icon_path,
)


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_application_icon_path_inside_package_tree() -> None:
    path = application_icon_path()
    package_root = Path(__file__).resolve().parents[1] / "mono365"
    assert package_root in path.parents
    assert path.name == "mono365.png"
    assert path.parent.name == "icons"


def test_png_icon_exists_and_non_empty() -> None:
    path = application_icon_path()
    assert path.is_file()
    assert path.stat().st_size > 0


def test_macos_icns_exists() -> None:
    path = macos_bundle_icon_path()
    assert path.is_file()
    assert path.suffix == ".icns"
    assert path.stat().st_size > 0


def test_windows_ico_exists() -> None:
    path = windows_executable_icon_path()
    assert path.is_file()
    assert path.suffix == ".ico"
    assert path.stat().st_size > 0


def test_configure_application_icon_sets_window_icon(qapp: QApplication) -> None:
    assert configure_application_icon(qapp) is True
    assert not qapp.windowIcon().isNull()


def test_configure_application_icon_missing_file_is_safe(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = tmp_path / "missing.png"
    monkeypatch.setattr(
        "mono365.resources.application_icon_path",
        lambda: missing,
    )
    assert not missing.is_file()
    assert configure_application_icon(qapp) is False
