"""Page title, supporting line, and optional trailing action."""

from __future__ import annotations

from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget


class PageHeader(QWidget):
    def __init__(
        self,
        title: str,
        description: str = "",
        *,
        trailing: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        title_label = QLabel(title)
        title_label.setObjectName("PageTitle")
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(title_label)
        if description:
            lede = QLabel(description)
            lede.setObjectName("Muted")
            lede.setWordWrap(True)
            layout.addWidget(lede)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addLayout(layout, 1)
        if trailing is not None:
            row.addWidget(trailing, 0)
