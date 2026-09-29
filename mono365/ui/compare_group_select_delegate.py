"""Centered, high-contrast checkbox painting for Compare User Groups."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QRect, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QStyledItemDelegate, QStyle, QStyleOptionViewItem

from mono365.ui.theme import COLORS

SELECT_COLUMN_WIDTH_PX = 76
SELECT_CHECKBOX_SIZE_PX = 19
SELECT_COLUMN_TOOLTIP = "Select groups to copy"


class CompareGroupSelectDelegate(QStyledItemDelegate):
    """Paints a larger, theme-aligned checkbox centered in the Select column."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index,
    ) -> None:
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())

        flags = index.flags()
        if not (flags & Qt.ItemFlag.ItemIsUserCheckable):
            painter.setPen(QColor(COLORS["muted"]))
            label = index.data(Qt.ItemDataRole.DisplayRole) or "—"
            painter.drawText(
                option.rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                str(label),
            )
            painter.restore()
            return

        checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
        box = self.checkbox_rect(option.rect)
        self._paint_checkbox(painter, box, checked)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if not (index.flags() & Qt.ItemFlag.ItemIsUserCheckable):
            return False
        if event.type() is not QEvent.Type.MouseButtonRelease:
            return False
        if event.button() is not Qt.MouseButton.LeftButton:
            return False
        if not self.checkbox_rect(option.rect).contains(event.position().toPoint()):
            return False
        current = index.data(Qt.ItemDataRole.CheckStateRole)
        new_state = (
            Qt.CheckState.Unchecked
            if current == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )
        return model.setData(index, new_state, Qt.ItemDataRole.CheckStateRole)

    @classmethod
    def checkbox_rect(cls, cell: QRect) -> QRect:
        side = SELECT_CHECKBOX_SIZE_PX
        x = cell.x() + (cell.width() - side) // 2
        y = cell.y() + (cell.height() - side) // 2
        return QRect(x, y, side, side)

    @staticmethod
    def _paint_checkbox(painter: QPainter, rect: QRect, checked: bool) -> None:
        border = QColor(COLORS["border"])
        if checked:
            painter.fillRect(rect, QColor(COLORS["accent_muted"]))
            border = QColor(COLORS["accent"])
        else:
            painter.fillRect(rect, QColor(COLORS["surface_raised"]))
        painter.setPen(QPen(border, 1.5))
        painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 3, 3)
        if not checked:
            return
        painter.setPen(QPen(QColor(COLORS["accent"]), 2.0))
        left = rect.left()
        top = rect.top()
        size = rect.width()
        painter.drawLine(left + 4, top + size // 2, left + size // 3, top + size - 5)
        painter.drawLine(left + size // 3, top + size - 5, left + size - 4, top + 5)
