"""Horizontal workflow step indicator."""

from __future__ import annotations

from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget


class WorkflowStepper(QWidget):
    def __init__(self, steps: tuple[str, ...], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: list[QLabel] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)
        for text in steps:
            label = QLabel(text)
            label.setObjectName("WorkflowStepInactive")
            self._labels.append(label)
            row.addWidget(label)
        row.addStretch(1)
        if self._labels:
            self.set_active(0)

    def set_step_text(self, index: int, text: str) -> None:
        if 0 <= index < len(self._labels):
            self._labels[index].setText(text)

    def set_active(self, index: int) -> None:
        for step_index, label in enumerate(self._labels):
            name = (
                "WorkflowStepActive"
                if step_index == index
                else "WorkflowStepInactive"
            )
            label.setObjectName(name)
            label.style().unpolish(label)
            label.style().polish(label)
