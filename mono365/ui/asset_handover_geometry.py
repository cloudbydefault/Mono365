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
    width = min(
        preferred.width(),
        int(available.width() * max_fraction),
        available.width(),
    )
    height = min(
        preferred.height(),
        int(available.height() * max_fraction),
        available.height(),
    )
    width = max(width, min(ABSOLUTE_MIN_WIDTH, available.width()))
    height = max(height, min(ABSOLUTE_MIN_HEIGHT, available.height()))
    return QSize(
        min(width, available.width()),
        min(height, available.height()),
    )


def clamp_top_left_in_work(top_left: QPoint, size: QSize, work: QRect) -> QPoint:
    if size.width() >= work.width():
        x = work.left()
    else:
        max_x = work.left() + work.width() - size.width()
        x = max(work.left(), min(top_left.x(), max_x))
    if size.height() >= work.height():
        y = work.top()
    else:
        max_y = work.top() + work.height() - size.height()
        y = max(work.top(), min(top_left.y(), max_y))
    return QPoint(x, y)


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
    dialog.move(clamp_top_left_in_work(top_left, size, work))
    return size
