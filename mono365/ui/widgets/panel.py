"""Compact panels shared by dashboard and empty-state views."""

from __future__ import annotations

from PyQt6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget


class StatusPanel(QFrame):
    def __init__(self, title: str, value: str, detail: str = "") -> None:
        super().__init__()
        self.setObjectName("Panel")
        self.setMinimumHeight(112)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )

        title_label = QLabel(title.upper())
        title_label.setObjectName("PanelTitle")
        value_label = QLabel(value)
        value_label.setObjectName("PanelValue")
        detail_label = QLabel(detail)
        detail_label.setObjectName("Muted")
        detail_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(7)
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        layout.addWidget(detail_label)
        layout.addStretch()


class EmptyStateView(QWidget):
    def __init__(self, title: str, description: str) -> None:
        super().__init__()
        title_label = QLabel(title)
        title_label.setObjectName("PageTitle")
        description_label = QLabel(description)
        description_label.setObjectName("Muted")
        description_label.setWordWrap(True)
        description_label.setMaximumWidth(620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(8)
        layout.addWidget(title_label)
        layout.addWidget(description_label)
        layout.addStretch()
