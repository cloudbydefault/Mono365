"""Bundled resource resolution for source checkouts and PyInstaller apps."""

from __future__ import annotations

import json
import os
import plistlib
import sys
from pathlib import Path

import pytest

from mono365 import __version__
from mono365.core.resources import (
    application_png_icon,
    bundled_resource,
    deployment_bootstrap_script,
    exchange_worker_script,
    macos_icns_icon,
    package_data_root,
    windows_ico_icon,
)
from mono365.deployment.bootstrap_runner import bootstrap_script_path
from mono365.exchange.worker import ExchangeWorkerClient
from mono365.resources import (
    application_icon_path,
    macos_bundle_icon_path,
    windows_executable_icon_path,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO_ROOT / "packaging" / "Mono365.spec"
BUILT_INFO_PLIST = REPO_ROOT / "dist" / "Mono365.app" / "Contents" / "Info.plist"


def test_version_is_release_candidate() -> None:
    assert __version__ == "0.27.0-rc.1"


def test_macos_spec_bundle_metadata() -> None:
    spec = SPEC_PATH.read_text(encoding="utf-8")
    assert '"CFBundleShortVersionString": "0.27.0"' in spec
    assert '"CFBundleVersion": "1"' in spec
    assert '"CFBundleVersion": "0.27.0-rc.1"' not in spec
    assert "PyQt6.QtSvg" in spec
    assert "mono365/resources/icons/ui" in spec


def test_operator_console_phosphor_icons_are_vendored() -> None:
    folder = REPO_ROOT / "mono365" / "resources" / "icons" / "ui"
    license_text = (folder / "LICENSE").read_text(encoding="utf-8")
    assert "Phosphor Icons" in license_text
    assert "MIT License" in license_text
    required = (
        "house",
        "user",
        "key",
        "laptop",
        "envelope-simple",
        "wrench",
        "clipboard-text",
        "clock",
        "gear",
        "list-bullets",
        "user-plus",
        "broom",
        "trash",
        "handshake",
        "arrow-right",
    )
    for name in required:
        assert (folder / f"{name}.svg").is_file()


def test_built_macos_app_info_plist_bundle_metadata() -> None:
    if not BUILT_INFO_PLIST.is_file():
        pytest.skip("Built Mono365.app is not present (run scripts/build_macos.sh locally)")
    info = plistlib.loads(BUILT_INFO_PLIST.read_bytes())
    assert info["CFBundleShortVersionString"] == "0.27.0"
    assert info["CFBundleVersion"] == "1"
    assert __version__ == "0.27.0-rc.1"


def test_source_tree_package_data_root() -> None:
    root = package_data_root()
    assert root == REPO_ROOT
    assert (root / "mono365").is_dir()


def test_source_tree_bootstrap_and_worker_and_icons() -> None:
    bootstrap = deployment_bootstrap_script()
    worker = exchange_worker_script()
    png = application_png_icon()
    icns = macos_icns_icon()
    ico = windows_ico_icon()
    assert bootstrap == REPO_ROOT / "mono365" / "deployment" / "bootstrap.ps1"
    assert worker == REPO_ROOT / "mono365" / "exchange" / "worker.ps1"
    assert bootstrap.is_file()
    assert worker.is_file()
    assert png.is_file() and png.stat().st_size > 0
    assert icns.is_file() and icns.stat().st_size > 0
    assert ico.is_file() and ico.stat().st_size > 0
    assert bootstrap_script_path() == bootstrap
    assert application_icon_path() == png
    assert macos_bundle_icon_path() == icns
    assert windows_executable_icon_path() == ico
    assert ExchangeWorkerClient()._worker_script == worker


def test_pyinstaller_meipass_resource_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = tmp_path / "mono365"
    (layout / "deployment").mkdir(parents=True)
    (layout / "exchange").mkdir()
    (layout / "resources" / "icons").mkdir(parents=True)
    bootstrap = layout / "deployment" / "bootstrap.ps1"
    worker = layout / "exchange" / "worker.ps1"
    png = layout / "resources" / "icons" / "mono365.png"
    icns = layout / "resources" / "icons" / "mono365.icns"
    bootstrap.write_text("Write-Output 'bootstrap'\n", encoding="utf-8")
    worker.write_text("Write-Output 'worker'\n", encoding="utf-8")
    png.write_bytes(b"png")
    icns.write_bytes(b"icns")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert package_data_root() == tmp_path
    assert bundled_resource("mono365", "deployment", "bootstrap.ps1") == bootstrap
    assert deployment_bootstrap_script() == bootstrap
    assert exchange_worker_script() == worker
    assert application_png_icon() == png
    assert macos_icns_icon() == icns
    assert bootstrap_script_path() == bootstrap
    assert ExchangeWorkerClient()._worker_script == worker


def test_frozen_without_meipass_uses_internal_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mac_os = tmp_path / "Mono365.app" / "Contents" / "MacOS"
    internal = mac_os / "_internal" / "mono365" / "deployment"
    internal.mkdir(parents=True)
    script = internal / "bootstrap.ps1"
    script.write_text("# packaged\n", encoding="utf-8")
    fake_exe = mac_os / "Mono365"
    fake_exe.write_text("", encoding="utf-8")
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    assert package_data_root() == mac_os / "_internal"
    assert deployment_bootstrap_script() == script


def test_packaging_smoke_helper_resolves_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from mono365.app import _run_packaging_smoke
    from mono365.core.paths import AppPaths
    from mono365.core.settings import SettingsStore
    from mono365.ui.main_window import MainWindow

    qapp = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    result = tmp_path / "smoke.json"
    monkeypatch.setenv("MONO365_SMOKE_RESULT", str(result))
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window.show()
    code = _run_packaging_smoke(qapp, window)
    assert code == 0
    payload = json.loads(result.read_text(encoding="utf-8"))
    assert payload["version"] == "0.27.0-rc.1"
    assert payload["settings_visible"] is True
    assert payload["resources"]["bootstrap_exists"] is True
    assert payload["resources"]["worker_exists"] is True
    window.close()

