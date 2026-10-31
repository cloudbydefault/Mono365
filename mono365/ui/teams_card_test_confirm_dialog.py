"""Themed confirmation for synthetic Teams Adaptive Card tests (Checkpoint D.2)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent, QTextOption
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry

_UPN_WIDGET_MAX_HEIGHT = 96


class UpnReadonlyDisplay(QPlainTextEdit):
    """Read-only UPN line: character wrap, grows with content, scrolls when very long."""

    def __init__(self, upn: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlainText(upn)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(False)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextBrowserInteraction
        )
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.document().setDefaultTextOption(option)
        self.document().setDocumentMargin(0)
        self.setStyleSheet(
            "QPlainTextEdit {"
            f" background: transparent; border: none; padding: 0; color: {COLORS['muted']};"
            " }"
        )
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )

    def upn_text(self) -> str:
        return self.toPlainText()

    def _ensure_block_layout(self) -> None:
        block = self.document().firstBlock()
        layout = self.document().documentLayout()
        if hasattr(layout, "ensureBlockLayout"):
            layout.ensureBlockLayout(block)

    def _sync_document_width(self) -> None:
        self.document().setTextWidth(float(max(self.viewport().width(), 1)))

    def _layout_content_height(self) -> int:
        self._sync_document_width()
        self._ensure_block_layout()
        block = self.document().firstBlock()
        layout = block.layout()
        if layout is None or layout.lineCount() < 1:
            return self.fontMetrics().lineSpacing()
        last_line = layout.lineAt(layout.lineCount() - 1)
        return int(last_line.y() + last_line.height())

    def _lines_fit_horizontally_in_viewport(self) -> bool:
        self._sync_document_width()
        self._ensure_block_layout()
        block = self.document().firstBlock()
        layout = block.layout()
        if layout is None:
            return True
        viewport_width = self.viewport().width()
        for index in range(layout.lineCount()):
            line = layout.lineAt(index)
            if line.naturalTextWidth() > viewport_width + 1:
                return False
        return True

    def _minimum_widget_height(self) -> int:
        return self._frame_and_margins_height() + self.fontMetrics().lineSpacing() + 2

    def _frame_and_margins_height(self) -> int:
        margins = self.contentsMargins()
        return self.frameWidth() * 2 + margins.top() + margins.bottom()

    def _widget_height_for_content(self, *, content_height: int) -> int:
        return self._frame_and_margins_height() + content_height + 2

    def refit(self, *, layout_width: int) -> None:
        width = max(layout_width, 200)
        self.setFixedWidth(width)
        self._sync_document_width()
        content_height = self._layout_content_height()
        needed = self._widget_height_for_content(content_height=content_height)
        min_height = self._minimum_widget_height()
        if needed <= _UPN_WIDGET_MAX_HEIGHT:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setFixedHeight(max(needed, min_height))
            return
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFixedHeight(_UPN_WIDGET_MAX_HEIGHT)

    def content_height_for_width(self, *, layout_width: int) -> int:
        self.refit(layout_width=layout_width)
        return self.height()

    def content_fits_without_vertical_scroll(self) -> bool:
        return self._layout_content_height() <= self.viewport().height()

    def vertical_scroll_available(self) -> bool:
        return self._layout_content_height() > self.viewport().height()

    def cursor_rect_in_viewport(self, position: int) -> bool:
        text = self.toPlainText()
        if not text:
            return True
        position = max(0, min(position, len(text) - 1))
        cursor = self.textCursor()
        cursor.setPosition(position)
        rect = self.cursorRect(cursor)
        if rect.isEmpty():
            return False
        viewport_rect = self.viewport().rect()
        return viewport_rect.intersects(rect)

    def full_upn_visible_without_scrolling(self) -> bool:
        text = self.toPlainText()
        if not text:
            return True
        if not self._lines_fit_horizontally_in_viewport():
            return False
        if not self.content_fits_without_vertical_scroll():
            return False
        return self.cursor_rect_in_viewport(0) and self.cursor_rect_in_viewport(len(text) - 1)

    def scroll_to_text_end(self) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def end_of_text_visible_in_viewport(self) -> bool:
        text = self.toPlainText()
        if not text:
            return True
        return self.cursor_rect_in_viewport(len(text) - 1)

    def viewport_shows_non_uniform_pixels(self) -> bool:
        image = self.viewport().grab().toImage()
        if image.isNull() or image.width() < 1 or image.height() < 1:
            return False
        reference = image.pixelColor(0, 0)
        for y in range(image.height()):
            for x in range(image.width()):
                if image.pixelColor(x, y) != reference:
                    return True
        return False


class TeamsCardTestConfirmDialog(QDialog):
    """Modal confirmation before sending a synthetic Adaptive Card test message."""

    def __init__(
        self,
        *,
        session: GraphSession,
        destination: TeamsDestination,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Send Teams test card")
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
        title = QLabel("Send Teams test card")
        title.setObjectName("SectionHeading")
        subtitle = QLabel("Review the destination before sending.")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        header_text.addWidget(title)
        header_text.addWidget(subtitle)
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

        security = QLabel(
            "Synthetic test only\n"
            "No real Temporary Access Pass values will be transmitted."
        )
        security.setObjectName("Muted")
        security.setWordWrap(True)
        outer.addWidget(security)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self._cancel_button = QPushButton("Cancel")
        self._cancel_button.clicked.connect(self.reject)
        self._send_button = QPushButton("Send test card")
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
        self._fit_upn_displays()

    def _content_width(self) -> int:
        return max(self.width() - 180, 280)

    def _fit_upn_displays(self) -> None:
        width = self._content_width()
        for display in (self._operator_upn_field, self._recipient_upn_field):
            display.refit(layout_width=width)
            display._sync_document_width()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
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
    ) -> bool:
        dialog = TeamsCardTestConfirmDialog(
            session=session,
            destination=destination,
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
