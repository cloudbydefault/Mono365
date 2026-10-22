"""Keyboard-accessible category/action card."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.theme import COLORS, mix_hex
from mono365.ui.widgets.icons import icon_registry


class ActionCard(QPushButton):
    """QAbstractButton card: Tab focus, Space/Enter activate."""

    def __init__(
        self,
        title: str,
        description: str,
        *,
        icon_name: str,
        accent: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self.setObjectName("ActionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAutoDefault(False)
        self.setDefault(False)
        self.setCheckable(False)
        self.setFlat(True)
        self.setAccessibleName(title)
        self.setAccessibleDescription(description)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(132)

        well = QLabel()
        well.setFixedSize(40, 40)
        well.setAlignment(Qt.AlignmentFlag.AlignCenter)
        well.setPixmap(icon_registry().pixmap(icon_name, accent, 20))
        well_bg = mix_hex(accent, COLORS["background"], 0.18)
        well_border = mix_hex(accent, COLORS["border"], 0.4)
        well.setStyleSheet(
            f"background: {well_bg}; border: 1px solid {well_border}; border-radius: 10px;"
        )

        open_label = QLabel("Open →")
        open_label.setObjectName("ActionCardOpen")
        open_label.setStyleSheet(f"color: {accent}; font-weight: 650;")
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(well)
        top.addStretch(1)
        top.addWidget(open_label)

        title_label = QLabel(title)
        title_label.setObjectName("ActionCardTitle")
        body = QLabel(description)
        body.setObjectName("ActionCardBody")
        body.setWordWrap(True)
        for child in (well, open_label, title_label, body):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        layout.addLayout(top)
        layout.addWidget(title_label)
        layout.addWidget(body, 1)

        fill = mix_hex(accent, COLORS["surface"], 0.08)
        hover = mix_hex(accent, COLORS["surface_raised"], 0.12)
        border = mix_hex(accent, COLORS["border"], 0.32)
        self.setStyleSheet(
            f"""
            QPushButton#ActionCard {{
                background: {fill};
                border: 1px solid {border};
                border-left: 3px solid {accent};
                border-radius: 10px;
                text-align: left;
                padding: 0px;
            }}
            QPushButton#ActionCard:hover {{
                background: {hover};
            }}
            QPushButton#ActionCard:focus {{
                border: 2px solid {COLORS["accent"]};
                border-left: 3px solid {accent};
            }}
            QPushButton#ActionCard:disabled {{
                background: {COLORS["surface"]};
                border: 1px solid {COLORS["border_subtle"]};
            }}
            """
        )

    def title(self) -> str:
        return self._title

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(max(hint.width(), 220), max(hint.height(), 148))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)
