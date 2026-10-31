"""Themed confirmation for synthetic Teams Adaptive Card tests (Checkpoint D.2)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent, QTextOption
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry

_UPN_SCROLL_VIEWPORT_MAX = 96
_UPN_DISPLAY_PADDING = 4


class UpnReadonlyDisplay(QWidget):
    """Read-only, wrapping UPN line with optional vertical scroll for extreme values."""

    def __init__(self, upn: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._field = QPlainTextEdit()
        self._field.setReadOnly(True)
        self._field.setPlainText(upn)
        self._field.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._field.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._field.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._field.setFrameShape(QFrame.Shape.NoFrame)
        self._field.setObjectName("Muted")
        self._field.setTabChangesFocus(False)
        self._field.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextBrowserInteraction
        )
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self._field.document().setDefaultTextOption(option)
        self._field.document().setDocumentMargin(0)
        self._scroll = QScrollArea()
        self._scroll.setWidget(self._field)
        self._scroll.setWidgetResizable(False)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self._scroll)
        self._layout_width = 280

    def upn_text(self) -> str:
        return self._field.toPlainText()

    def _apply_layout_width(self, *, layout_width: int) -> None:
        width = max(layout_width, 200)
        self._layout_width = width
        self._field.setFixedWidth(width)
        self._field.document().setTextWidth(float(width))

    def _ensure_block_layout(self) -> None:
        block = self._field.document().firstBlock()
        layout = self._field.document().documentLayout()
        if hasattr(layout, "ensureBlockLayout"):
            layout.ensureBlockLayout(block)

    def _document_height(self) -> int:
        self._ensure_block_layout()
        return int(self._field.document().size().height()) + _UPN_DISPLAY_PADDING

    def wrapped_line_count(self) -> int:
        block = self._field.document().firstBlock()
        layout = block.layout()
        if layout is None:
            return 1
        return max(1, layout.lineCount())

    def _line_number_for_position(self, position: int) -> int | None:
        self._ensure_block_layout()
        block = self._field.document().firstBlock()
        layout = block.layout()
        if layout is None:
            return None
        line = layout.lineForTextPosition(position)
        if not line.isValid():
            return None
        return line.lineNumber()

    def suffix_starts_after_first_line(self, suffix: str) -> bool:
        text = self._field.toPlainText()
        if suffix not in text:
            return False
        position = text.rindex(suffix)
        line_number = self._line_number_for_position(position)
        if line_number is None:
            return False
        return line_number >= 1

    def final_characters_render_after_first_line(self, *, char_count: int = 1) -> bool:
        text = self.upn_text()
        if not text or char_count < 1:
            return False
        char_count = min(char_count, len(text))
        position = len(text) - char_count
        line_number = self._line_number_for_position(position)
        if line_number is None:
            return False
        return line_number >= 1

    def refit(self, *, layout_width: int) -> None:
        self._apply_layout_width(layout_width=layout_width)
        needed = self._document_height()
        if needed <= _UPN_SCROLL_VIEWPORT_MAX:
            self._scroll.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self._field.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self._scroll.setFixedHeight(needed)
            self._field.setFixedHeight(max(needed - _UPN_DISPLAY_PADDING, 1))
            return
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._field.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._scroll.setFixedHeight(_UPN_SCROLL_VIEWPORT_MAX)
        self._field.setFixedHeight(max(needed - _UPN_DISPLAY_PADDING, 1))

    def content_height_for_width(self, *, layout_width: int) -> int:
        self._apply_layout_width(layout_width=layout_width)
        return self._document_height()

    def content_fits_without_vertical_scroll(self) -> bool:
        return self._scroll.verticalScrollBar().maximum() == 0

    def vertical_scroll_available(self) -> bool:
        return self._scroll.verticalScrollBar().maximum() > 0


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
