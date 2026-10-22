"""Dialogs for action target entry and execution confirmation."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_DISABLE_USERS,
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
)
from mono365.actions.plan import ActionPlan, TargetEligibility
from mono365.targets.models import TargetType
from mono365.targets.selection import TargetSelectionStore


class ActionTargetChooserDialog(QDialog):
    def __init__(
        self,
        action_label: str,
        targets: TargetSelectionStore,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(action_label)
        self.setMinimumSize(760, 400)
        self.resize(960, 520)
        self.setSizeGripEnabled(True)
        self._paste_result: str | None = None
        self._use_basket = False
        basket_count = len(
            tuple(item for item in targets.snapshot() if item.target_type is TargetType.USER)
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        intro = QLabel(
            "Add users by UPN, email, Entra object ID, or exact display name. "
            "Every target is verified against live Microsoft Graph before "
            "execution."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self._paste = QPlainTextEdit()
        self._paste.setPlaceholderText("user@contoso.com\nAdele Vance")
        self._paste.setMinimumHeight(140)
        layout.addWidget(self._paste, 1)

        buttons = QHBoxLayout()
        use_basket = QPushButton(f"Use selected targets ({basket_count})")
        use_basket.setEnabled(basket_count > 0)
        use_basket.clicked.connect(self._choose_basket)
        continue_button = QPushButton("Resolve users")
        continue_button.setObjectName("PrimaryAction")
        continue_button.clicked.connect(self._choose_paste)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(use_basket)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(continue_button)
        layout.addLayout(buttons)
        self._targets = targets

    def _choose_basket(self) -> None:
        self._use_basket = True
        self.accept()

    def _choose_paste(self) -> None:
        self._paste_result = self._paste.toPlainText()
        self.accept()

    @property
    def use_basket(self) -> bool:
        return self._use_basket

    @property
    def pasted_text(self) -> str:
        return self._paste_result or ""


class ActionConfirmDialog(QDialog):
    def __init__(
        self,
        plan: ActionPlan,
        parent=None,
        *,
        offboarding_confirmation: str | None = None,
        group_copy_confirmation: str | None = None,
        group_management_confirmation: str | None = None,
        access_package_management_confirmation: str | None = None,
        autopilot_deregistration_confirmation: str | None = None,
        intune_device_delete_confirmation: str | None = None,
        intune_device_delete_wipe: bool = False,
        intune_device_delete_lines: tuple[str, ...] = (),
        shared_mailbox_delegation_confirmation: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Confirm action")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Action: {plan.action_label}"))
        layout.addWidget(QLabel(f"Targets: {plan.eligible_target_count}"))
        layout.addWidget(QLabel(f"Tenant: {plan.tenant_id}"))
        if plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            heading = QLabel("AUTOPILOT DEREGISTRATION")
            heading.setWordWrap(True)
            layout.addWidget(heading)
            count = QLabel(
                f"{plan.eligible_target_count} registrations will be removed."
            )
            count.setWordWrap(True)
            layout.addWidget(count)
            untouched = QLabel("This does not delete Intune or Entra records.")
            untouched.setWordWrap(True)
            layout.addWidget(untouched)
            rechecked = QLabel(
                "Microsoft Intune correlation was rechecked before this preview."
            )
            rechecked.setWordWrap(True)
            layout.addWidget(rechecked)
            if autopilot_deregistration_confirmation:
                scope = QLabel(autopilot_deregistration_confirmation)
                scope.setWordWrap(True)
                layout.addWidget(scope)
        elif plan.action_id == ACTION_DELETE_INTUNE_DEVICES:
            heading = QLabel(
                "INTUNE DEVICE DELETE — WIPE EFFECT"
                if intune_device_delete_wipe
                else "INTUNE DEVICE DELETE"
            )
            heading.setWordWrap(True)
            layout.addWidget(heading)
            for line in intune_device_delete_lines:
                label = QLabel(line)
                label.setWordWrap(True)
                if intune_device_delete_wipe and "FACTORY RESET" in line:
                    label.setObjectName("DestructiveWarning")
                layout.addWidget(label)
            if intune_device_delete_confirmation:
                scope = QLabel(intune_device_delete_confirmation)
                scope.setWordWrap(True)
                layout.addWidget(scope)
        elif plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            if shared_mailbox_delegation_confirmation:
                scope = QLabel(shared_mailbox_delegation_confirmation)
                scope.setWordWrap(True)
                layout.addWidget(scope)
        elif offboarding_confirmation:
            scope = QLabel(offboarding_confirmation)
            scope.setWordWrap(True)
            layout.addWidget(scope)
        elif group_copy_confirmation:
            scope = QLabel(group_copy_confirmation)
            scope.setWordWrap(True)
            layout.addWidget(scope)
        elif group_management_confirmation:
            scope = QLabel(group_management_confirmation)
            scope.setWordWrap(True)
            layout.addWidget(scope)
        elif access_package_management_confirmation:
            scope = QLabel(access_package_management_confirmation)
            scope.setWordWrap(True)
            layout.addWidget(scope)
        elif plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            layout.addWidget(
                QLabel(
                    "This action grants direct group memberships to the target user "
                    "in Microsoft Entra ID."
                )
            )
        else:
            layout.addWidget(
                QLabel(
                    "This will change live Microsoft 365 state for the selected users."
                )
            )
        warnings = _plan_warnings(plan)
        if warnings:
            warning_box = QLabel("\n".join(warnings))
            warning_box.setWordWrap(True)
            layout.addWidget(warning_box)
        self._typed: QLineEdit | None = None
        typed_actions = {
            ACTION_DISABLE_USERS: "DISABLE",
            ACTION_RESET_PASSWORD: "RESET",
            ACTION_CREATE_TAP: "TAP",
            ACTION_OFFBOARD_USERS: "OFFBOARD",
            ACTION_COPY_GROUP_MEMBERSHIPS: "COPY",
            ACTION_MANAGE_GROUP_MEMBERSHIPS: "GROUPS",
            ACTION_MANAGE_ACCESS_PACKAGES: "PACKAGES",
        }
        confirm_token = typed_actions.get(plan.action_id)
        case_sensitive = False
        if plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            confirm_token = "DELETE AUTOPILOT"
            case_sensitive = True
        elif plan.action_id == ACTION_DELETE_INTUNE_DEVICES:
            confirm_token = (
                "WIPE AND DELETE INTUNE"
                if intune_device_delete_wipe
                else "DELETE INTUNE"
            )
            case_sensitive = True
        elif plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            confirm_token = "EXCHANGE PERMISSIONS"
            case_sensitive = True
        elif plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
            confirm_token = "APPLY MEMBERSHIP"
            case_sensitive = True
        if confirm_token is not None:
            layout.addWidget(QLabel(f"Type {confirm_token} to confirm:"))
            self._typed = QLineEdit()
            layout.addWidget(self._typed)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.Cancel
        )
        if confirm_token is not None:
            buttons.button(QDialogButtonBox.StandardButton.Yes).setText("Execute")
            buttons.button(QDialogButtonBox.StandardButton.Yes).setEnabled(False)

            def _typed_matches(text: str, token: str = confirm_token, exact: bool = case_sensitive) -> bool:
                if exact:
                    return text == token
                return text.strip().upper() == token

            self._typed.textChanged.connect(
                lambda text: buttons.button(
                    QDialogButtonBox.StandardButton.Yes
                ).setEnabled(_typed_matches(text))
            )
        else:
            buttons.button(QDialogButtonBox.StandardButton.Yes).setText("Execute")
        execute = buttons.button(QDialogButtonBox.StandardButton.Yes)
        if plan.action_id in {
            ACTION_OFFBOARD_USERS,
            ACTION_DELETE_INTUNE_DEVICES,
            ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        }:
            execute.setObjectName("DestructiveAction")
        else:
            execute.setObjectName("PrimaryAction")
        execute.style().unpolish(execute)
        execute.style().polish(execute)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def _plan_warnings(plan: ActionPlan) -> tuple[str, ...]:
    messages: list[str] = []
    for item in plan.targets:
        for warning in item.warnings:
            label = (
                item.target.serial_number
                or item.target.user_principal_name
                or item.target.display_name
                or "Target"
            )
            messages.append(f"{label}: {warning}")
    if plan.action_id == ACTION_REVOKE_SESSIONS and not any(
        "Mono365 session" in message for message in messages
    ):
        operator_id = plan.operator.object_id
        for item in plan.targets:
            target_id = item.target.object_id
            if (
                target_id
                and target_id.casefold() == operator_id.casefold()
                and item.eligibility is TargetEligibility.ELIGIBLE
            ):
                messages.append(
                    "The signed-in operator is included. The current Mono365 "
                    "session may be affected."
                )
                break
    return tuple(messages)


def inform_action_blocked(parent, message: str) -> None:
    QMessageBox.warning(parent, "Action blocked", message)
