"""Initial geometry for the Asset Handover studio dialog."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QDialog, QWidget

PREFERRED_ASSET_HANDOVER_WIDTH = 960
PREFERRED_ASSET_HANDOVER_HEIGHT = 680
MAX_AVAILABLE_SCREEN_FRACTION = 0.88
ABSOLUTE_MIN_WIDTH = 520
ABSOLUTE_MIN_HEIGHT = 420


def preferred_asset_handover_size() -> QSize:
    return QSize(PREFERRED_ASSET_HANDOVER_WIDTH, PREFERRED_ASSET_HANDOVER_HEIGHT)


def clamp_dialog_size_to_available(
    preferred: QSize,
    available: QRect,
    *,
    max_fraction: float = MAX_AVAILABLE_SCREEN_FRACTION,
) -> QSize:
    max_width = max(ABSOLUTE_MIN_WIDTH, int(available.width() * max_fraction))
    max_height = max(ABSOLUTE_MIN_HEIGHT, int(available.height() * max_fraction))
    width = min(preferred.width(), max_width, available.width())
    height = min(preferred.height(), max_height, available.height())
    return QSize(
        max(ABSOLUTE_MIN_WIDTH, width),
        max(ABSOLUTE_MIN_HEIGHT, height),
    )


def apply_asset_handover_initial_geometry(
    dialog: QDialog,
    parent: QWidget | None = None,
    *,
    available: QRect | None = None,
) -> QSize:
    """Size and center the dialog within the screen working area (not maximized)."""

    dialog.setWindowState(dialog.windowState() & ~Qt.WindowState.WindowMaximized)
    screen = None
    if parent is not None:
        screen = parent.screen()
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    work = available if available is not None else (
        screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)
    )
    size = clamp_dialog_size_to_available(preferred_asset_handover_size(), work)
    dialog.resize(size)
    if parent is not None and parent.isVisible():
        anchor = parent.frameGeometry().center()
    else:
        anchor = work.center()
    top_left = QPoint(
        anchor.x() - size.width() // 2,
        anchor.y() - size.height() // 2,
    )
    dialog.move(top_left)
    return size
