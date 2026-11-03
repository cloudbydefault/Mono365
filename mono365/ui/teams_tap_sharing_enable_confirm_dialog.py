"""Themed confirmation before enabling persistent Teams TAP sharing."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry

_MAIN_MESSAGE = (
    "Real Temporary Access Pass credentials may be sent through Microsoft Teams "
    "to a verified coworker."
)
_ACKNOWLEDGEMENT = (
    "This acknowledgement records your local decision for this tenant and "
    "signed-in operator. It is not independent proof of Security approval."
)


class TeamsTapSharingEnableConfirmDialog(QDialog):
    """Modal confirmation before persisting Teams TAP sharing authorization."""

    def __init__(
        self,
        *,
        tenant_id: str,
        organization_name: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TeamsTapSharingEnableConfirmDialog")
        self.setWindowTitle("Enable Teams TAP sharing")
        self.setModal(True)
        self.setMinimumWidth(520)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 14)
        outer.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        icon = QLabel()
        icon.setPixmap(icon_registry().pixmap("key", COLORS["accent"], 28))
        icon.setAccessibleName("Enable TAP sharing")
        header_row.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        header_text = QVBoxLayout()
        header_text.setSpacing(4)
        title = QLabel("Enable Teams TAP sharing")
        title.setObjectName("SectionHeading")
        subtitle = QLabel("Temporary Access Pass sharing authorization")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        header_text.addWidget(title)
        header_text.addWidget(subtitle)
        header_row.addLayout(header_text, stretch=1)
        outer.addLayout(header_row)

        message = QLabel(_MAIN_MESSAGE)
        message.setWordWrap(True)
        outer.addWidget(message)

        context = QWidget()
        form = QFormLayout(context)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._tenant_value = _selectable_label(tenant_id)
        self._tenant_value.setObjectName("TeamsTapSharingEnableConfirmTenant")
        self._organization_value = _selectable_label(organization_name)
        self._organization_value.setObjectName("TeamsTapSharingEnableConfirmOrganization")
        form.addRow(_field_label("Tenant ID"), self._tenant_value)
        form.addRow(_field_label("Organization"), self._organization_value)
        outer.addWidget(context)

        note = QLabel(_ACKNOWLEDGEMENT)
        note.setObjectName("Muted")
        note.setWordWrap(True)
        outer.addWidget(note)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self._cancel_button = QPushButton("Cancel")
        self._cancel_button.setObjectName("TeamsTapSharingEnableConfirmCancel")
        self._cancel_button.clicked.connect(self.reject)
        self._enable_button = QPushButton("Enable sharing")
        self._enable_button.setObjectName("PrimaryAction")
        self._enable_button.clicked.connect(self.accept)
        footer.addWidget(self._cancel_button)
        footer.addWidget(self._enable_button)
        outer.addLayout(footer)

        self._cancel_button.setDefault(True)
        self._cancel_button.setAutoDefault(True)
        self._enable_button.setDefault(False)
        self._enable_button.setAutoDefault(False)
        self._cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)

        self.adjustSize()
        target_width = min(max(self.width(), 520), 580)
        self.resize(target_width, self.sizeHint().height())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    @staticmethod
    def confirm(
        *,
        parent,
        tenant_id: str,
        organization_name: str,
    ) -> bool:
        dialog = TeamsTapSharingEnableConfirmDialog(
            tenant_id=tenant_id,
            organization_name=organization_name,
            parent=parent,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted


def _field_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("SectionHeading")
    return label


def _selectable_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label
