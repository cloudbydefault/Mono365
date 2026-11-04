"""Themed confirmation for synthetic Teams Adaptive Card tests (Checkpoint D.2)."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt, QRectF, QSize
from PyQt6.QtGui import (
    QAbstractTextDocumentLayout,
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextOption,
)
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry

_UPN_WIDGET_MAX_HEIGHT = 120
_UPN_VIEWPORT_EXTRA = 8
_VISUAL_PIXEL_DIFF_THRESHOLD = 22
_MIN_TEXT_PIXEL_DIFF = 24


class UpnReadonlyDisplay(QFrame):
    """Read-only UPN: paints a QTextDocument with WrapAnywhere (composites reliably)."""

    def __init__(self, upn: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UpnReadonlyField")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAutoFillBackground(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._configure_palette()
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._document = QTextDocument()
        self._document.setPlainText(upn)
        text_format = QTextCharFormat()
        text_format.setForeground(QColor(COLORS["muted"]))
        cursor = QTextCursor(self._document)
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.mergeCharFormat(text_format)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self._document.setDefaultTextOption(option)
        self._document.setDocumentMargin(2)
        self._cursor = QTextCursor(self._document)
        self._select_anchor = 0
        self._scroll_offset = 0
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )

    def _configure_palette(self) -> None:
        background = QColor(COLORS["background"])
        foreground = QColor(COLORS["muted"])
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, background)
        palette.setColor(QPalette.ColorRole.Base, background)
        palette.setColor(QPalette.ColorRole.Text, foreground)
        self.setPalette(palette)

    def upn_text(self) -> str:
        return self._document.toPlainText()

    def document(self) -> QTextDocument:
        return self._document

    def minimum_usable_viewport_height(self) -> int:
        metrics = self.fontMetrics()
        document_margin = int(self._document.documentMargin()) * 2
        return metrics.lineSpacing() + document_margin + _UPN_VIEWPORT_EXTRA

    def _layout_content_height(self, *, layout_width: int) -> int:
        self._document.setTextWidth(float(max(layout_width, 200)))
        layout = self._document.documentLayout()
        content = int(layout.documentSize().height()) + 2
        return max(content, self.minimum_usable_viewport_height())

    def _lines_fit_horizontally(self, *, layout_width: int) -> bool:
        self._document.setTextWidth(float(max(layout_width, 200)))
        block = self._document.firstBlock()
        text_layout = block.layout()
        if text_layout is None:
            return True
        for index in range(text_layout.lineCount()):
            line = text_layout.lineAt(index)
            if line.naturalTextWidth() > self.width() + 1:
                return False
        return True

    def refit(self, *, layout_width: int) -> None:
        width = max(layout_width, 200)
        self.setFixedWidth(width)
        content_height = self._layout_content_height(layout_width=width)
        if content_height <= _UPN_WIDGET_MAX_HEIGHT:
            self._scroll_offset = 0
            self.setFixedHeight(content_height)
            return
        self.setFixedHeight(_UPN_WIDGET_MAX_HEIGHT)
        overflow = content_height - self.height()
        self._scroll_offset = min(self._scroll_offset, max(0, overflow))

    def content_height_for_width(self, *, layout_width: int) -> int:
        self.refit(layout_width=layout_width)
        return self.height()

    def content_fits_without_vertical_scroll(self) -> bool:
        return self._layout_content_height(layout_width=self.width()) <= self.height()

    def vertical_scroll_available(self) -> bool:
        return self._layout_content_height(layout_width=self.width()) > self.height()

    def _line_number_for_position(self, position: int) -> int | None:
        block = self._document.firstBlock()
        text_layout = block.layout()
        if text_layout is None:
            return None
        line = text_layout.lineForTextPosition(position)
        if not line.isValid():
            return None
        return line.lineNumber()

    def _lines_fit_horizontally_in_viewport(self, *, layout_width: int) -> bool:
        return self._lines_fit_horizontally(layout_width=layout_width)

    def _cursor_rectangle(self, position: int) -> QRectF:
        block = self._document.firstBlock()
        text_layout = block.layout()
        if text_layout is None:
            return QRectF()
        position = max(0, min(position, len(self.upn_text()) - 1))
        line = text_layout.lineForTextPosition(position)
        if not line.isValid():
            return QRectF()
        block_rect = self._document.documentLayout().blockBoundingRect(block)
        line_rect = line.rect().translated(block_rect.topLeft())
        return line_rect.translated(0, -self._scroll_offset)

    def cursor_rect_in_viewport(self, position: int) -> bool:
        text = self.upn_text()
        if not text:
            return True
        rect = self._cursor_rectangle(position)
        if rect.isEmpty():
            return False
        visible = QRectF(0, 0, float(self.width()), float(self.height()))
        return visible.intersects(rect)

    def full_upn_visible_without_scrolling(self, *, layout_width: int | None = None) -> bool:
        text = self.upn_text()
        if not text:
            return True
        width = layout_width if layout_width is not None else self.width()
        if not self._lines_fit_horizontally(layout_width=width):
            return False
        if not self.content_fits_without_vertical_scroll():
            return False
        return self.cursor_rect_in_viewport(0) and self.cursor_rect_in_viewport(len(text) - 1)

    def scroll_to_text_end(self) -> None:
        overflow = self._layout_content_height(layout_width=self.width()) - self.height()
        self._scroll_offset = max(0, overflow)
        self.update()

    def scroll_to_text_start(self) -> None:
        self._scroll_offset = 0
        self.update()

    def end_of_text_visible_in_viewport(self) -> bool:
        text = self.upn_text()
        if not text:
            return True
        return self.cursor_rect_in_viewport(len(text) - 1)

    @staticmethod
    def _color_channel_distance(left: QColor, right: QColor) -> int:
        return max(
            abs(left.red() - right.red()),
            abs(left.green() - right.green()),
            abs(left.blue() - right.blue()),
        )

    def _minimum_text_pixel_difference(self) -> int:
        text_length = len(self.upn_text())
        if text_length == 0:
            return _MIN_TEXT_PIXEL_DIFF
        return max(_MIN_TEXT_PIXEL_DIFF, min(text_length * 2, 500))

    def _blank_baseline_image(self) -> QImage:
        ratio = self.devicePixelRatioF()
        size = self.size()
        if size.width() < 1 or size.height() < 1:
            return QImage()
        image = QImage(
            QSize(int(size.width() * ratio), int(size.height() * ratio)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.setDevicePixelRatio(ratio)
        image.fill(QColor(COLORS["background"]))
        return image

    def _foreground_difference_pixel_count(
        self,
        rendered: QImage,
        baseline: QImage,
    ) -> int:
        if rendered.isNull() or baseline.isNull():
            return 0
        if rendered.size() != baseline.size():
            baseline = baseline.scaled(
                rendered.size(),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        different = 0
        for y in range(rendered.height()):
            for x in range(rendered.width()):
                if self._color_channel_distance(
                    rendered.pixelColor(x, y),
                    baseline.pixelColor(x, y),
                ) >= _VISUAL_PIXEL_DIFF_THRESHOLD:
                    different += 1
        return different

    def foreground_text_pixel_difference(self, image: QImage | None = None) -> int:
        if image is None:
            image = self.grab().toImage()
        return self._foreground_difference_pixel_count(image, self._blank_baseline_image())

    def renders_readable_upn(self) -> bool:
        if self.height() < self.minimum_usable_viewport_height():
            return False
        if not self.upn_text():
            return False
        rendered = self.grab().toImage()
        if rendered.isNull():
            return False
        difference = self._foreground_difference_pixel_count(
            rendered,
            self._blank_baseline_image(),
        )
        return difference >= self._minimum_text_pixel_difference()

    def upn_visible_in_dialog_grab(self, dialog: QWidget) -> bool:
        if self.height() < self.minimum_usable_viewport_height():
            return False
        if not self.upn_text():
            return False
        snapshot = dialog.grab().toImage()
        if snapshot.isNull():
            return False
        ratio = snapshot.devicePixelRatioF()
        origin = self.mapTo(dialog, self.rect().topLeft())
        region = snapshot.copy(
            int(origin.x() * ratio),
            int(origin.y() * ratio),
            int(self.width() * ratio),
            int(self.height() * ratio),
        )
        if region.isNull() or region.width() < 1 or region.height() < 1:
            return False
        difference = self._foreground_difference_pixel_count(
            region,
            self._blank_baseline_image(),
        )
        return difference >= self._minimum_text_pixel_difference()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.Window))
        painter.translate(0, -self._scroll_offset)
        context = QAbstractTextDocumentLayout.PaintContext()
        self._document.documentLayout().draw(painter, context)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self._cursor = self._cursor_at(event.position())
        self._select_anchor = self._cursor.position()
        self._cursor.clearSelection()
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not event.buttons() & Qt.MouseButton.LeftButton:
            return super().mouseMoveEvent(event)
        self._cursor = self._cursor_at(event.position())
        self._cursor.setPosition(self._select_anchor, QTextCursor.MoveMode.KeepAnchor)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        if not self.vertical_scroll_available():
            event.ignore()
            return
        delta = event.angleDelta().y()
        overflow = self._layout_content_height(layout_width=self.width()) - self.height()
        step = self.fontMetrics().lineSpacing()
        if delta > 0:
            self._scroll_offset = max(0, self._scroll_offset - step)
        elif delta < 0:
            self._scroll_offset = min(max(0, overflow), self._scroll_offset + step)
        self.update()
        event.accept()

    def _cursor_at(self, point: QPointF) -> QTextCursor:
        layout = self._document.documentLayout()
        position = layout.hitTest(
            QPointF(point.x(), point.y() + self._scroll_offset),
            Qt.HitTestAccuracy.TextCursorUnderMouse,
        )
        cursor = QTextCursor(self._document)
        if position >= 0:
            cursor.setPosition(position)
        return cursor


class TeamsCardTestConfirmDialog(QDialog):
    """Modal confirmation before sending a synthetic Teams messaging experiment."""

    def __init__(
        self,
        *,
        session: GraphSession,
        destination: TeamsDestination,
        test_kind: str = "adaptive_card",
        parent=None,
    ) -> None:
        super().__init__(parent)
        if test_kind == "graph_codeblock":
            window_title = "Send native TAP message test"
            heading = "Send native TAP message test"
            subtitle = "Synthetic Graph HTML layout with native code block Copy."
            security = (
                "Synthetic test only\n"
                "Uses SYNTH-CARD-TEST-* in native Graph HTML code blocks. "
                "No real Temporary Access Pass values will be transmitted."
            )
            send_label = "Send native TAP test"
        elif test_kind == "hybrid_card_copy":
            window_title = "Send hybrid card + Copy test"
            heading = "Send hybrid card + Copy test"
            subtitle = (
                "Adaptive Card layout without embedded pass; credential in native "
                "Graph HTML with Copy."
            )
            security = (
                "Synthetic test only\n"
                "Uses SYNTH-CARD-TEST-* once in a native code block only. "
                "The Adaptive Card JSON does not contain the pass. "
                "No real Temporary Access Pass values will be transmitted."
            )
            send_label = "Send hybrid test"
        elif test_kind == "hybrid_two_account":
            window_title = "Send hybrid two-account test"
            heading = "Send hybrid two-account test"
            subtitle = (
                "Two synthetic accounts on one Adaptive Card with paired native "
                "Copy code blocks."
            )
            security = (
                "Synthetic test only\n"
                "Uses SYNTH-CARD-TEST-0001 and SYNTH-CARD-TEST-0002 once each in "
                "native code blocks. Adaptive Card JSON contains no pass values. "
                "No real Temporary Access Pass values will be transmitted."
            )
            send_label = "Send two-account test"
        else:
            window_title = "Send Teams test card"
            heading = "Send Teams test card"
            subtitle = "Review the destination before sending."
            security = (
                "Synthetic test only\n"
                "No real Temporary Access Pass values will be transmitted."
            )
            send_label = "Send test card"
        self.setWindowTitle(window_title)
        self.setModal(True)
        self.setMinimumWidth(480)
        self._submitted = False

        operator = session.operator
        operator_name = (operator.display_name if operator else None) or "—"
        operator_upn = (operator.user_principal_name if operator else None) or "—"
        recipient_name = destination.peer_display_name or "—"
        recipient_upn = destination.peer_user_principal_name or "—"
        destination_type = _destination_type_label(destination.kind)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 14)
        outer.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        icon = QLabel()
        icon.setPixmap(
            icon_registry().pixmap("envelope-simple", COLORS["accent"], 28)
        )
        icon.setAccessibleName("Send message")
        header_row.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        header_text = QVBoxLayout()
        header_text.setSpacing(4)
        title = QLabel(heading)
        title.setObjectName("SectionHeading")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("Muted")
        subtitle_label.setWordWrap(True)
        header_text.addWidget(title)
        header_text.addWidget(subtitle_label)
        header_row.addLayout(header_text, stretch=1)
        outer.addLayout(header_row)

        identity = QWidget()
        form = QFormLayout(identity)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        operator_block, self._operator_upn_field = _identity_block(operator_name, operator_upn)
        recipient_block, self._recipient_upn_field = _identity_block(
            recipient_name,
            recipient_upn,
        )
        form.addRow(_field_label("Sending as"), operator_block)
        form.addRow(_field_label("Teams recipient"), recipient_block)
        form.addRow(
            _field_label("Destination type"),
            _wrap_label(destination_type),
        )
        outer.addWidget(identity)

        security = QLabel(security)
        security.setObjectName("Muted")
        security.setWordWrap(True)
        outer.addWidget(security)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self._cancel_button = QPushButton("Cancel")
        self._cancel_button.clicked.connect(self.reject)
        self._send_button = QPushButton(send_label)
        self._send_button.setObjectName("PrimaryAction")
        self._send_button.clicked.connect(self._confirm_send)
        footer.addWidget(self._cancel_button)
        footer.addWidget(self._send_button)
        outer.addLayout(footer)

        self._cancel_button.setDefault(True)
        self._cancel_button.setAutoDefault(True)
        self._send_button.setDefault(False)
        self._send_button.setAutoDefault(False)
        self._cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)

        self.adjustSize()
        self.resize(max(self.width(), 560), self.sizeHint().height())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_upn_displays()

    def _content_width(self) -> int:
        return max(self.width() - 180, 280)

    def _fit_upn_displays(self) -> None:
        width = self._content_width()
        for display in (self._operator_upn_field, self._recipient_upn_field):
            display.refit(layout_width=width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._fit_upn_displays()

    def _confirm_send(self) -> None:
        if self._submitted:
            return
        self._submitted = True
        self._send_button.setEnabled(False)
        self._cancel_button.setEnabled(False)
        self.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    @staticmethod
    def confirm(
        *,
        parent,
        session: GraphSession,
        destination: TeamsDestination,
        test_kind: str = "adaptive_card",
    ) -> bool:
        dialog = TeamsCardTestConfirmDialog(
            session=session,
            destination=destination,
            test_kind=test_kind,
            parent=parent,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted


def _destination_type_label(kind: TeamsDestinationKind) -> str:
    if kind is TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        return "Verified 1:1 Teams chat"
    if kind is TeamsDestinationKind.OPERATOR_SELF_CHAT:
        return "Operator self-chat"
    return "Verified Teams chat"


def _field_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("SectionHeading")
    return label


def _wrap_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _identity_block(display_name: str, upn: str) -> tuple[QWidget, UpnReadonlyDisplay]:
    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    name_label = QLabel(display_name)
    name_label.setWordWrap(True)
    name_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    upn_display = UpnReadonlyDisplay(upn)
    layout.addWidget(name_label)
    layout.addWidget(upn_display)
    return container, upn_display
