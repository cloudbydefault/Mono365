"""Password reset options before Action Center preview."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.password_reset_config import (
    PasswordResetMode,
    PasswordResetOptions,
    validate_password_reset_options,
)
from mono365.actions.password_reset_generator import generate_strong_password
from mono365.actions.plan import ActionPlanTarget, TargetEligibility


class PasswordResetOptionsDialog(QDialog):
    def __init__(
        self,
        targets: tuple[ActionPlanTarget, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Reset password options")
        self.resize(980, 660)
        self.setMinimumSize(900, 600)
        self._eligible = tuple(
            item for item in targets if item.eligibility is TargetEligibility.ELIGIBLE
        )
        self._bulk = len(self._eligible) > 1
        self._accepted_options: PasswordResetOptions | None = None
        self._manual_password = ""

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Selected user(s)"))
        user_list = QPlainTextEdit()
        user_list.setReadOnly(True)
        user_list.setMaximumHeight(120)
        lines = []
        for item in self._eligible:
            target = item.target
            name = target.display_name or "—"
            upn = target.user_principal_name or "—"
            lines.append(f"{name} — {upn}")
        user_list.setPlainText("\n".join(lines) or "—")
        layout.addWidget(user_list)

        general = QGroupBox("General options")
        general_layout = QVBoxLayout(general)
        self._force_change = QCheckBox("Force user to change password at next sign-in")
        self._force_change.setChecked(True)
        self._force_change.setEnabled(False)
        general_layout.addWidget(self._force_change)
        general_layout.addWidget(
            QLabel("Required by the Microsoft Graph password reset flow.")
        )
        self._unique = QCheckBox("Generate one unique password per user")
        self._unique.setChecked(True)
        self._unique.setEnabled(False)
        general_layout.addWidget(self._unique)
        general_layout.addWidget(
            QLabel("Mono365 generates a separate password for every user.")
        )
        layout.addWidget(general)

        mode_box = QGroupBox("Password mode")
        mode_layout = QVBoxLayout(mode_box)
        self._mode_strong = QRadioButton("Generate strong password")
        self._mode_passphrase = QRadioButton("Generate passphrase (Coming next)")
        self._mode_manual = QRadioButton("Enter password manually")
        self._mode_strong.setChecked(True)
        self._mode_passphrase.setEnabled(False)
        if self._bulk:
            self._mode_manual.setEnabled(False)
            mode_layout.addWidget(
                QLabel("Manual password mode is available for a single user only.")
            )
        mode_layout.addWidget(self._mode_strong)
        mode_layout.addWidget(self._mode_passphrase)
        mode_layout.addWidget(self._mode_manual)
        layout.addWidget(mode_box)

        self._strong_box = QGroupBox("Strong password options")
        strong_form = QFormLayout(self._strong_box)
        self._length = QSpinBox()
        self._length.setRange(12, 64)
        self._length.setValue(14)
        strong_form.addRow("Length:", self._length)
        self._upper = QCheckBox("Uppercase letters")
        self._lower = QCheckBox("Lowercase letters")
        self._numbers = QCheckBox("Numbers")
        self._symbols = QCheckBox("Symbols")
        for box in (self._upper, self._lower, self._numbers, self._symbols):
            box.setChecked(True)
            strong_form.addRow(box)
        layout.addWidget(self._strong_box)

        self._example_box = QGroupBox("Example")
        example_layout = QVBoxLayout(self._example_box)
        example_layout.addWidget(
            QLabel("Example only — this password will not be used.")
        )
        self._example = QLineEdit()
        self._example.setReadOnly(True)
        example_layout.addWidget(self._example)
        self._preview_button = QPushButton("Generate preview")
        self._preview_button.clicked.connect(self._generate_preview)
        example_layout.addWidget(self._preview_button)
        layout.addWidget(self._example_box)

        self._manual_box = QGroupBox("Manual password")
        manual_layout = QFormLayout(self._manual_box)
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
            QLabel("Microsoft Graph will validate the password against tenant policy.")
        )
        layout.addWidget(self._manual_box)

        self._mode_strong.toggled.connect(self._update_mode_visibility)
        self._mode_manual.toggled.connect(self._update_mode_visibility)
        self._update_mode_visibility()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Continue to preview")
        buttons.accepted.connect(self._accept_options)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def options(self) -> PasswordResetOptions | None:
        return self._accepted_options

    def take_manual_password(self) -> str:
        value = self._manual_password
        self._manual_password = ""
        return value

    def _update_mode_visibility(self) -> None:
        strong = self._mode_strong.isChecked()
        manual = self._mode_manual.isChecked() and self._mode_manual.isEnabled()
        self._strong_box.setEnabled(strong)
        self._length.setEnabled(strong)
        self._upper.setEnabled(strong)
        self._lower.setEnabled(strong)
        self._numbers.setEnabled(strong)
        self._symbols.setEnabled(strong)
        self._example_box.setEnabled(strong)
        self._preview_button.setEnabled(strong)
        if not strong:
            self._example.clear()
        self._manual_box.setEnabled(manual)
        self._manual_password_field.setEnabled(manual)
        self._manual_confirm_field.setEnabled(manual)
        self._show_manual.setEnabled(manual)
        if not manual:
            self._manual_password_field.clear()
            self._manual_confirm_field.clear()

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

    def _current_options(self) -> PasswordResetOptions:
        mode = PasswordResetMode.STRONG
        if self._mode_manual.isChecked():
            mode = PasswordResetMode.MANUAL
        return PasswordResetOptions(
            mode=mode,
            length=self._length.value(),
            include_uppercase=self._upper.isChecked(),
            include_lowercase=self._lower.isChecked(),
            include_numbers=self._numbers.isChecked(),
            include_symbols=self._symbols.isChecked(),
            unique_per_user=True,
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

    def reject(self) -> None:
        self._scrub_fields()
        self._manual_password = ""
        super().reject()

    def done(self, result: int) -> None:
        if result != self.DialogCode.Accepted:
            self._scrub_fields()
            self._manual_password = ""
        super().done(result)
