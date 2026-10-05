"""Handwritten and typed signature capture for Asset Handover."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

PAD_WIDTH = 420
PAD_HEIGHT = 140
INK = QColor("#1B2430")
PAPER = QColor("#FFFFFF")
BORDER = QColor("#C5CED6")


class SignatureCanvas(QWidget):
    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(PAD_WIDTH, PAD_HEIGHT)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(False)
        self._strokes: list[list[QPointF]] = []
        self._current: list[QPointF] = []
        self._typed = ""
        self._image: QImage | None = None

    def has_mark(self) -> bool:
        if self._image is not None and not self._image.isNull():
            return True
        if self._typed.strip():
            return True
        return any(len(stroke) > 1 for stroke in self._strokes)

    def signature_kind(self) -> str | None:
        if self._typed.strip():
            return "typed"
        if self._image is not None and not self._image.isNull():
            return "saved"
        if any(len(stroke) > 1 for stroke in self._strokes):
            return "drawn"
        return None

    def typed_text(self) -> str:
        return self._typed

    def set_typed_text(self, text: str) -> None:
        self._typed = text
        self._strokes.clear()
        self._current.clear()
        self._image = None
        self.update()
        self.changed.emit()

    def load_image(self, image: QImage) -> None:
        self._image = QImage(image)
        self._typed = ""
        self._strokes.clear()
        self._current.clear()
        self.update()
        self.changed.emit()

    def clear(self) -> None:
        self._strokes.clear()
        self._current.clear()
        self._typed = ""
        self._image = None
        self.update()
        self.changed.emit()

    def to_image(self) -> QImage:
        image = QImage(self.width(), self.height(), QImage.Format.Format_ARGB32)
        image.fill(PAPER)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint(painter)
        painter.end()
        return image

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._typed = ""
        self._image = None
        self._current = [event.position()]
        self._strokes.append(self._current)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if not self._current:
            self._current = [event.position()]
            self._strokes.append(self._current)
        self._current.append(event.position())
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._current:
            self._current.append(event.position())
        self._current = []
        self.changed.emit()

    def paintEvent(self, event) -> None:  # noqa: ANN001
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), PAPER)
        painter.setPen(QPen(BORDER, 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        self._paint(painter)
        painter.end()

    def _paint(self, painter: QPainter) -> None:
        if self._image is not None and not self._image.isNull():
            scaled = self._image.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawImage(0, 0, scaled)
            return
        if self._typed.strip():
            painter.setPen(INK)
            font = QFont("Times New Roman")
            font.setItalic(True)
            font.setPointSize(22)
            painter.setFont(font)
            painter.drawText(
                self.rect().adjusted(12, 8, -12, -8),
                Qt.AlignmentFlag.AlignCenter,
                self._typed.strip(),
            )
            return
        painter.setPen(QPen(INK, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for stroke in self._strokes:
            for index in range(1, len(stroke)):
                painter.drawLine(stroke[index - 1], stroke[index])


class SignaturePad(QWidget):
    changed = pyqtSignal()

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = title
        heading = QLabel(title)
        heading.setObjectName("PanelValue")
        self.canvas = SignatureCanvas()
        self.canvas.changed.connect(self.changed.emit)
        self.type_input = QLineEdit()
        self.type_input.setPlaceholderText("Type signature")
        self.type_input.setObjectName(f"{title}TypedInput")
        apply_typed = QPushButton("Type Signature")
        apply_typed.setObjectName(f"{title}TypeButton")
        apply_typed.clicked.connect(self._apply_typed)
        clear = QPushButton("Clear")
        clear.setObjectName(f"{title}ClearButton")
        clear.clicked.connect(self.clear)
        tools = QHBoxLayout()
        tools.addWidget(self.type_input, 1)
        tools.addWidget(apply_typed)
        tools.addWidget(clear)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(heading)
        layout.addWidget(self.canvas)
        layout.addLayout(tools)

    def has_mark(self) -> bool:
        return self.canvas.has_mark()

    def typed_text(self) -> str:
        return self.canvas.typed_text()

    def signature_kind(self) -> str | None:
        return self.canvas.signature_kind()

    def to_image(self) -> QImage:
        return self.canvas.to_image()

    def clear(self) -> None:
        self.type_input.clear()
        self.canvas.clear()

    def set_typed_text(self, text: str) -> None:
        self.type_input.setText(text)
        self.canvas.set_typed_text(text)

    def load_image(self, image: QImage) -> None:
        self.canvas.load_image(image)

    def _apply_typed(self) -> None:
        text = self.type_input.text().strip()
        if not text:
            return
        self.canvas.set_typed_text(text)
