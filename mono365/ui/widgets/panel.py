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
        self.value_label = QLabel(value)
        self.value_label.setObjectName("PanelValue")
        self.detail_label = QLabel(detail)
        self.detail_label.setObjectName("Muted")
        self.detail_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(7)
        layout.addWidget(title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.detail_label)
        layout.addStretch()

    def set_content(self, value: str, detail: str) -> None:
        self.value_label.setText(value)
        self.detail_label.setText(detail)


class EmptyStateView(QWidget):
    def __init__(self, title: str, description: str) -> None:
        super().__init__()
        title_label = QLabel(title)
        title_label.setObjectName("PageTitle")
        self._description_label = QLabel(description)
        self._description_label.setObjectName("Muted")
        self._description_label.setWordWrap(True)
        self._description_label.setMaximumWidth(620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(8)
        layout.addWidget(title_label)
        layout.addWidget(self._description_label)
        layout.addStretch()

    def set_description(self, text: str) -> None:
        self._description_label.setText(text)
