"""Password reset options before Action Center preview."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.password_reset_config import (
    PasswordResetMode,
    PasswordResetOptions,
    validate_password_reset_options,
)
from mono365.actions.password_reset_generator import (
    generate_passphrase,
    generate_strong_password,
)
from mono365.actions.plan import ActionPlanTarget, TargetEligibility

_STRONG_MODE_INDEX = 0
_PASSPHRASE_MODE_INDEX = 1
_MANUAL_MODE_INDEX = 2


class PasswordResetOptionsDialog(QDialog):
    def __init__(
        self,
        targets: tuple[ActionPlanTarget, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Reset password options")
        self.resize(1000, 720)
        self.setMinimumSize(880, 620)
        self._eligible = tuple(
            item for item in targets if item.eligibility is TargetEligibility.ELIGIBLE
        )
        self._bulk = len(self._eligible) > 1
        self._accepted_options: PasswordResetOptions | None = None
        self._manual_password = ""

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

        general = QGroupBox("General options")
        general_layout = QVBoxLayout(general)
        general_layout.setSpacing(6)
        self._force_change = QCheckBox("Force user to change password at next sign-in")
        self._force_change.setChecked(True)
        self._force_change.setEnabled(False)
        general_layout.addWidget(self._force_change)
        self._force_change_helper = _muted_label(
            "Required by the Microsoft Graph password reset flow."
        )
        general_layout.addWidget(self._force_change_helper)
        self._unique = QCheckBox("Generate one unique password per user")
        self._unique.setChecked(True)
        self._unique.setEnabled(False)
        general_layout.addWidget(self._unique)
        self._unique_helper = _muted_label(
            "Mono365 generates a separate password for every user."
        )
        general_layout.addWidget(self._unique_helper)
        layout.addWidget(general)

        mode_box = QGroupBox("Password mode")
        mode_layout = QVBoxLayout(mode_box)
        mode_layout.setSpacing(4)
        self._mode_strong = QRadioButton("Generate strong password")
        self._mode_passphrase = QRadioButton("Generate passphrase")
        self._mode_manual = QRadioButton("Enter password manually")
        self._mode_strong.setChecked(True)
        if self._bulk:
            self._mode_manual.setEnabled(False)
            mode_layout.addWidget(
                _muted_label("Manual password mode is available for a single user only.")
            )
        mode_layout.addWidget(self._mode_strong)
        mode_layout.addWidget(self._mode_passphrase)
        mode_layout.addWidget(self._mode_manual)
        layout.addWidget(mode_box)

        self._mode_stack = QStackedWidget()
        self._strong_page = QWidget()
        strong_page_layout = QVBoxLayout(self._strong_page)
        strong_page_layout.setContentsMargins(0, 0, 0, 0)
        strong_page_layout.setSpacing(14)

        self._strong_box = QGroupBox("Strong password options")
        strong_inner = QVBoxLayout(self._strong_box)
        strong_inner.setSpacing(8)
        length_row = QHBoxLayout()
        length_row.addWidget(QLabel("Length:"))
        self._length = QSpinBox()
        self._length.setRange(12, 64)
        self._length.setValue(14)
        self._length.setMaximumWidth(100)
        self._length.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        length_row.addWidget(self._length)
        length_row.addStretch(1)
        strong_inner.addLayout(length_row)
        self._upper = QCheckBox("Uppercase letters")
        self._lower = QCheckBox("Lowercase letters")
        self._numbers = QCheckBox("Numbers")
        self._symbols = QCheckBox("Symbols")
        for box in (self._upper, self._lower, self._numbers, self._symbols):
            box.setChecked(True)
            strong_inner.addWidget(box)
        strong_page_layout.addWidget(self._strong_box)

        self._example_box = QGroupBox("Example")
        example_layout = QVBoxLayout(self._example_box)
        example_layout.setSpacing(8)
        example_layout.addWidget(
            _muted_label("Example only — this password will not be used.")
        )
        self._example = QLineEdit()
        self._example.setReadOnly(True)
        example_layout.addWidget(self._example)
        self._preview_button = QPushButton("Generate preview")
        self._preview_button.clicked.connect(self._generate_preview)
        example_layout.addWidget(self._preview_button, 0, Qt.AlignmentFlag.AlignLeft)
        strong_page_layout.addWidget(self._example_box)
        strong_page_layout.addStretch(0)

        self._passphrase_page = QWidget()
        passphrase_page_layout = QVBoxLayout(self._passphrase_page)
        passphrase_page_layout.setContentsMargins(0, 0, 0, 0)
        passphrase_page_layout.setSpacing(14)

        self._passphrase_box = QGroupBox("Passphrase options")
        passphrase_inner = QVBoxLayout(self._passphrase_box)
        passphrase_inner.setSpacing(8)
        words_row = QHBoxLayout()
        words_row.addWidget(QLabel("Words:"))
        self._passphrase_words = QSpinBox()
        self._passphrase_words.setRange(5, 8)
        self._passphrase_words.setValue(6)
        self._passphrase_words.setMaximumWidth(100)
        self._passphrase_words.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        words_row.addWidget(self._passphrase_words)
        words_row.addStretch(1)
        passphrase_inner.addLayout(words_row)
        passphrase_inner.addWidget(QLabel("Separator:"))
        sep_row = QHBoxLayout()
        self._sep_dash = QRadioButton("-")
        self._sep_dot = QRadioButton(".")
        self._sep_underscore = QRadioButton("_")
        self._sep_dash.setChecked(True)
        for button in (self._sep_dash, self._sep_dot, self._sep_underscore):
            sep_row.addWidget(button)
        sep_row.addStretch(1)
        passphrase_inner.addLayout(sep_row)
        self._suffix_enabled = QCheckBox("Add numeric suffix")
        self._suffix_enabled.setChecked(True)
        passphrase_inner.addWidget(self._suffix_enabled)
        suffix_row = QHBoxLayout()
        suffix_row.addWidget(QLabel("Digits:"))
        self._suffix_digits = QSpinBox()
        self._suffix_digits.setRange(2, 4)
        self._suffix_digits.setValue(2)
        self._suffix_digits.setMaximumWidth(100)
        self._suffix_digits.setSizePolicy(
            QSizePolicy.Policy.Fixed,
            QSizePolicy.Policy.Fixed,
        )
        suffix_row.addWidget(self._suffix_digits)
        suffix_row.addStretch(1)
        passphrase_inner.addLayout(suffix_row)
        self._suffix_enabled.toggled.connect(self._suffix_digits.setEnabled)
        passphrase_inner.addWidget(
            _muted_label(
                "Microsoft Graph validates the generated credential against the "
                "tenant's password and banned-password policies."
            )
        )
        passphrase_page_layout.addWidget(self._passphrase_box)

        self._passphrase_example_box = QGroupBox("Example")
        passphrase_example_layout = QVBoxLayout(self._passphrase_example_box)
        passphrase_example_layout.setSpacing(8)
        passphrase_example_layout.addWidget(
            _muted_label("Example only — this passphrase will not be used.")
        )
        self._passphrase_example = QLineEdit()
        self._passphrase_example.setReadOnly(True)
        passphrase_example_layout.addWidget(self._passphrase_example)
        self._passphrase_preview_button = QPushButton("Generate preview")
        self._passphrase_preview_button.clicked.connect(self._generate_passphrase_preview)
        passphrase_example_layout.addWidget(
            self._passphrase_preview_button,
            0,
            Qt.AlignmentFlag.AlignLeft,
        )
        passphrase_page_layout.addWidget(self._passphrase_example_box)
        passphrase_page_layout.addStretch(0)

        self._manual_page = QWidget()
        manual_page_layout = QVBoxLayout(self._manual_page)
        manual_page_layout.setContentsMargins(0, 0, 0, 0)
        self._manual_box = QGroupBox("Manual password")
        manual_layout = QFormLayout(self._manual_box)
        manual_layout.setVerticalSpacing(10)
        self._manual_password_field = QLineEdit()
        self._manual_password_field.setEchoMode(QLineEdit.EchoMode.Password)
        self._manual_confirm_field = QLineEdit()
        self._manual_confirm_field.setEchoMode(QLineEdit.EchoMode.Password)
        self._show_manual = QCheckBox("Show passwords")
        self._show_manual.toggled.connect(self._toggle_manual_visibility)
        manual_layout.addRow("New temporary password:", self._manual_password_field)
        manual_layout.addRow("Confirm password:", self._manual_confirm_field)
        manual_layout.addRow(self._show_manual)
        manual_layout.addRow(
            _muted_label(
                "Microsoft Graph will validate the password against tenant policy."
            )
        )
        manual_page_layout.addWidget(self._manual_box)
        manual_page_layout.addStretch(0)

        self._mode_stack.addWidget(self._strong_page)
        self._mode_stack.addWidget(self._passphrase_page)
        self._mode_stack.addWidget(self._manual_page)
        layout.addWidget(self._mode_stack, 1)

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

        self._mode_strong.toggled.connect(self._update_mode_stack)
        self._mode_passphrase.toggled.connect(self._update_mode_stack)
        self._mode_manual.toggled.connect(self._update_mode_stack)
        self._update_mode_stack()

    @property
    def options(self) -> PasswordResetOptions | None:
        return self._accepted_options

    def take_manual_password(self) -> str:
        value = self._manual_password
        self._manual_password = ""
        return value

    def _update_mode_stack(self) -> None:
        if self._mode_manual.isChecked() and self._mode_manual.isEnabled():
            self._mode_stack.setCurrentIndex(_MANUAL_MODE_INDEX)
            return
        if self._mode_passphrase.isChecked():
            self._mode_stack.setCurrentIndex(_PASSPHRASE_MODE_INDEX)
            self._manual_password_field.clear()
            self._manual_confirm_field.clear()
            self._show_manual.setChecked(False)
            return
        self._mode_stack.setCurrentIndex(_STRONG_MODE_INDEX)
        self._manual_password_field.clear()
        self._manual_confirm_field.clear()
        self._show_manual.setChecked(False)

    def _toggle_manual_visibility(self, checked: bool) -> None:
        mode = (
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self._manual_password_field.setEchoMode(mode)
        self._manual_confirm_field.setEchoMode(mode)

    def _generate_preview(self) -> None:
        options = self._current_options()
        try:
            validate_password_reset_options(
                options,
                target_count=len(self._eligible),
            )
            sample = generate_strong_password(options)
        except ValueError:
            self._example.clear()
            return
        self._example.setText(sample)

    def _generate_passphrase_preview(self) -> None:
        options = self._current_options()
        try:
            validate_password_reset_options(
                options,
                target_count=len(self._eligible),
            )
            sample = generate_passphrase(options)
        except ValueError:
            self._passphrase_example.clear()
            return
        self._passphrase_example.setText(sample)

    def _passphrase_separator(self) -> str:
        if self._sep_dot.isChecked():
            return "."
        if self._sep_underscore.isChecked():
            return "_"
        return "-"

    def _current_options(self) -> PasswordResetOptions:
        mode = PasswordResetMode.STRONG
        if self._mode_passphrase.isChecked():
            mode = PasswordResetMode.PASSPHRASE
        elif self._mode_manual.isChecked():
            mode = PasswordResetMode.MANUAL
        return PasswordResetOptions(
            mode=mode,
            length=self._length.value(),
            include_uppercase=self._upper.isChecked(),
            include_lowercase=self._lower.isChecked(),
            include_numbers=self._numbers.isChecked(),
            include_symbols=self._symbols.isChecked(),
            unique_per_user=True,
            passphrase_word_count=self._passphrase_words.value(),
            passphrase_separator=self._passphrase_separator(),
            passphrase_numeric_suffix_enabled=self._suffix_enabled.isChecked(),
            passphrase_numeric_suffix_digits=self._suffix_digits.value(),
        )

    def _accept_options(self) -> None:
        options = self._current_options()
        manual_password = ""
        if options.mode is PasswordResetMode.MANUAL:
            manual_password = self._manual_password_field.text()
            confirm = self._manual_confirm_field.text()
            if len(manual_password) < 8:
                QMessageBox.warning(
                    self,
                    "Invalid password",
                    "Manual passwords must contain at least 8 characters.",
                )
                return
            if manual_password != confirm:
                QMessageBox.warning(
                    self,
                    "Invalid password",
                    "Password and confirmation do not match.",
                )
                return
        try:
            validate_password_reset_options(
                options,
                target_count=len(self._eligible),
                manual_password=manual_password,
            )
        except ValueError as error:
            QMessageBox.warning(self, "Invalid password options", str(error))
            return
        self._manual_password = (
            manual_password if options.mode is PasswordResetMode.MANUAL else ""
        )
        self._accepted_options = options
        self._scrub_fields()
        self.accept()

    def _scrub_fields(self) -> None:
        self._manual_password_field.clear()
        self._manual_confirm_field.clear()
        self._example.clear()
        self._passphrase_example.clear()

    def reject(self) -> None:
        self._scrub_fields()
        self._manual_password = ""
        super().reject()

    def done(self, result: int) -> None:
        if result != self.DialogCode.Accepted:
            self._scrub_fields()
            self._manual_password = ""
        super().done(result)


def _muted_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setWordWrap(True)
    return label
