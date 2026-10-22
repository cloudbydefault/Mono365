"""Temporary Access Pass options before Action Center preview."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.tap_config import TapOptions, validate_tap_options


class TapOptionsDialog(QDialog):
    def __init__(
        self,
        targets: tuple[ActionPlanTarget, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Generate Temporary Access Pass")
        self.resize(1000, 650)
        self.setMinimumSize(880, 560)
        self._eligible = tuple(
            item for item in targets if item.eligibility is TargetEligibility.ELIGIBLE
        )
        self._accepted_options: TapOptions | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        self._scroll_area = QScrollArea()
        self._scroll_area.setObjectName("SettingsScrollArea")
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        content.setObjectName("PageScrollContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 4, 12, 4)
        layout.setSpacing(14)

        layout.addWidget(QLabel("Selected user(s)"))
        self._user_list = QPlainTextEdit()
        self._user_list.setReadOnly(True)
        self._user_list.setMinimumHeight(60)
        self._user_list.setMaximumHeight(110)
        lines = []
        for item in self._eligible:
            target = item.target
            name = target.display_name or "—"
            upn = target.user_principal_name or "—"
            lines.append(f"{name} — {upn}")
        self._user_list.setPlainText("\n".join(lines) or "—")
        layout.addWidget(self._user_list)

        options_box = QGroupBox("Temporary Access Pass options")
        options_layout = QVBoxLayout(options_box)
        options_layout.setSpacing(8)
        lifetime_row = QHBoxLayout()
        lifetime_row.addWidget(QLabel("Lifetime (minutes):"))
        self._lifetime = QSpinBox()
        self._lifetime.setRange(10, 43200)
        self._lifetime.setValue(60)
        self._lifetime.setMaximumWidth(100)
        self._lifetime.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        lifetime_row.addWidget(self._lifetime)
        lifetime_row.addStretch(1)
        options_layout.addLayout(lifetime_row)
        self._one_time = QCheckBox("Generate one-time use TAP")
        self._one_time.setChecked(True)
        options_layout.addWidget(self._one_time)
        self._copy = QCheckBox("Copy TAP(s) to clipboard after generation")
        options_layout.addWidget(self._copy)
        layout.addWidget(options_box)

        info = QLabel(
            "A Temporary Access Pass will be generated for each selected user.\n"
            "The actual TAP value is returned only at creation time, so keep it safely."
        )
        info.setObjectName("Muted")
        info.setWordWrap(True)
        layout.addWidget(info)
        layout.addStretch(0)

        self._scroll_area.setWidget(content)
        outer.addWidget(self._scroll_area, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        continue_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        continue_button.setText("Continue to preview")
        continue_button.setObjectName("PrimaryAction")
        continue_button.style().unpolish(continue_button)
        continue_button.style().polish(continue_button)
        buttons.accepted.connect(self._accept_options)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    @property
    def options(self) -> TapOptions | None:
        return self._accepted_options

    def _current_options(self) -> TapOptions:
        return TapOptions(
            lifetime_minutes=self._lifetime.value(),
            is_usable_once=self._one_time.isChecked(),
            copy_to_clipboard=self._copy.isChecked(),
        )

    def _accept_options(self) -> None:
        options = self._current_options()
        try:
            validate_tap_options(options)
        except ValueError as error:
            from PyQt6.QtWidgets import QMessageBox

            QMessageBox.warning(self, "Invalid TAP options", str(error))
            return
        self._accepted_options = options
        self.accept()
