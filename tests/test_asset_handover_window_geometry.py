"""Asset Handover dialog geometry and navigation ampersand fixes."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, QRect, QSize, Qt
from PyQt6.QtWidgets import QApplication, QDialog, QSizePolicy, QWidget

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.asset_handover_geometry import (
    PREFERRED_ASSET_HANDOVER_HEIGHT,
    PREFERRED_ASSET_HANDOVER_WIDTH,
    apply_asset_handover_initial_geometry,
    clamp_dialog_size_to_available,
    clamp_top_left_in_work,
    preferred_asset_handover_size,
)
from mono365.ui.asset_handover_studio import AssetHandoverStudio
from mono365.ui.main_window import MainWindow
from mono365.ui.qt_labels import escape_ampersand_for_button
from tests.test_asset_handover_studio_ui import _service


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_escape_ampersand_for_button() -> None:
    assert escape_ampersand_for_button("Devices & Assets") == "Devices && Assets"
    assert escape_ampersand_for_button("Exchange") == "Exchange"


def test_devices_section_title_and_route_key(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    assert window._section_titles["devices"] == "Devices & Assets"
    assert "devices" in window._navigation_buttons
    button = window._navigation_buttons["devices"]
    assert button.text() == escape_ampersand_for_button("Devices & Assets")
    window.close()


def test_navigate_command_keeps_single_ampersand(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    matches = [
        command
        for command in window._commands.search()
        if command.command_id == "navigate.devices"
    ]
    assert len(matches) == 1
    assert matches[0].label == "Go to Devices & Assets"
    window.close()


def test_preferred_size_is_not_legacy_fixed_dialog() -> None:
    size = preferred_asset_handover_size()
    assert size.width() == PREFERRED_ASSET_HANDOVER_WIDTH
    assert size.height() == PREFERRED_ASSET_HANDOVER_HEIGHT
    assert size.width() != 1100
    assert size.height() != 760


def test_clamp_dialog_size_to_small_available_screen() -> None:
    available = QRect(0, 0, 800, 600)
    size = clamp_dialog_size_to_available(QSize(960, 680), available)
    assert size.width() <= available.width()
    assert size.height() <= available.height()
    assert size.width() <= int(800 * 0.88)
    assert size.height() <= int(600 * 0.88)
    assert size.width() < 960 or size.height() < 680


def test_clamp_size_never_exceeds_tiny_available_area() -> None:
    available = QRect(0, 0, 400, 300)
    size = clamp_dialog_size_to_available(QSize(960, 680), available)
    assert size.width() <= available.width()
    assert size.height() <= available.height()


def test_clamp_size_smaller_than_absolute_minimum() -> None:
    available = QRect(0, 0, 480, 360)
    size = clamp_dialog_size_to_available(QSize(960, 680), available)
    assert size.width() <= 480
    assert size.height() <= 360
    assert size.width() < 520
    assert size.height() < 420


def _dialog_fits_work(dialog: QDialog, work: QRect) -> bool:
    geo = dialog.frameGeometry()
    return (
        geo.left() >= work.left()
        and geo.top() >= work.top()
        and geo.right() <= work.right()
        and geo.bottom() <= work.bottom()
    )


def test_dialog_clamped_when_parent_near_right_bottom_edge(qapp) -> None:
    work = QRect(0, 0, 1000, 800)
    parent = QWidget()
    parent.setGeometry(QRect(850, 650, 120, 80))
    parent.show()
    dialog = QDialog(parent)
    size = apply_asset_handover_initial_geometry(
        dialog,
        parent=parent,
        available=work,
    )
    assert _dialog_fits_work(dialog, work)
    assert dialog.width() == size.width()
    parent.close()


def test_dialog_clamped_when_parent_near_left_top_edge(qapp) -> None:
    work = QRect(0, 0, 1000, 800)
    parent = QWidget()
    parent.setGeometry(QRect(0, 0, 120, 80))
    parent.show()
    dialog = QDialog(parent)
    apply_asset_handover_initial_geometry(dialog, parent=parent, available=work)
    assert _dialog_fits_work(dialog, work)
    parent.close()


def test_clamp_top_left_in_work_edges() -> None:
    work = QRect(0, 0, 100, 80)
    size = QSize(60, 40)
    assert clamp_top_left_in_work(QPoint(90, 70), size, work) == QPoint(40, 40)
    assert clamp_top_left_in_work(QPoint(-20, -10), size, work) == QPoint(0, 0)


def test_apply_geometry_uses_available_screen(tmp_path: Path, qapp) -> None:
    studio = AssetHandoverStudio(_service(tmp_path), graph=None)
    available = QRect(100, 50, 900, 700)
    size = apply_asset_handover_initial_geometry(
        studio,
        parent=None,
        available=available,
    )
    assert size.width() <= available.width()
    assert size.height() <= available.height()
    assert studio.width() == size.width()
    assert studio.height() == size.height()
    assert not studio.windowState() & Qt.WindowState.WindowMaximized


def test_asset_handover_studio_remains_resizable(tmp_path: Path, qapp) -> None:
    studio = AssetHandoverStudio(_service(tmp_path), graph=None)
    policy = studio.sizePolicy()
    assert policy.horizontalPolicy() != QSizePolicy.Policy.Fixed
    assert policy.verticalPolicy() != QSizePolicy.Policy.Fixed
    studio.resize(720, 540)
    assert studio.width() == 720
    assert studio.height() == 540


def test_asset_handover_studio_source_has_no_fixed_1100_by_760() -> None:
    source = Path("mono365/ui/asset_handover_studio.py").read_text(encoding="utf-8")
    assert "1100" not in source
    assert "760" not in source
