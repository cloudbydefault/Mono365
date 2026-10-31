"""Themed confirmation for synthetic Teams Adaptive Card tests (Checkpoint D.2)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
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

_IDENTITY_FIELD_MIN_HEIGHT = 36
_IDENTITY_FIELD_MAX_HEIGHT = 120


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
        self.resize(560, 320)
        self.setMinimumSize(480, 280)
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
        self._operator_identity = _identity_field(operator_name, operator_upn)
        self._recipient_identity = _identity_field(recipient_name, recipient_upn)
        form.addRow(_field_label("Sending as"), self._operator_identity)
        form.addRow(_field_label("Teams recipient"), self._recipient_identity)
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
        self._fit_identity_field_heights()

    def _fit_identity_field_heights(self) -> None:
        content_width = max(self.width() - 180, 280)
        for field in (self._operator_identity, self._recipient_identity):
            _resize_identity_field(field, width=content_width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_identity_field_heights()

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


def _identity_field(display_name: str, upn: str) -> QPlainTextEdit:
    field = QPlainTextEdit()
    field.setReadOnly(True)
    field.setPlainText(f"{display_name}\n{upn}")
    field.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    field.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    field.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    field.setFrameShape(QFrame.Shape.NoFrame)
    field.setObjectName("Muted")
    field.setTabChangesFocus(False)
    field.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextBrowserInteraction
    )
    field.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Minimum,
    )
    field.document().setDocumentMargin(0)
    return field


def _resize_identity_field(field: QPlainTextEdit, *, width: int) -> None:
    field.document().setTextWidth(float(width))
    doc_height = int(field.document().size().height()) + 6
    field.setFixedHeight(
        min(
            max(doc_height, _IDENTITY_FIELD_MIN_HEIGHT),
            _IDENTITY_FIELD_MAX_HEIGHT,
        )
    )
