"""Dialogs for action target entry and execution confirmation."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DELETE_USERS,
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
from mono365.actions.user_delete_preview import delete_users_confirm_token
from mono365.targets.models import TargetType
from mono365.targets.selection import TargetSelectionStore

_DEFAULT_CONFIRM_WIDTH = 760
_DEFAULT_CONFIRM_HEIGHT = 520


def apply_confirm_dialog_geometry(dialog: QDialog) -> None:
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        dialog.resize(_DEFAULT_CONFIRM_WIDTH, _DEFAULT_CONFIRM_HEIGHT)
        return
    available = screen.availableGeometry()
    width = min(_DEFAULT_CONFIRM_WIDTH, max(480, available.width() - 48))
    height = min(_DEFAULT_CONFIRM_HEIGHT, max(360, available.height() - 96))
    dialog.resize(width, height)
    dialog.setMinimumSize(min(480, width), min(360, height))
    dialog.setMaximumSize(available.width() - 24, available.height() - 24)
    dialog.setSizeGripEnabled(True)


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


def _confirm_detail_paragraphs(
    plan: ActionPlan,
    *,
    offboarding_confirmation: str | None = None,
    group_copy_confirmation: str | None = None,
    group_management_confirmation: str | None = None,
    access_package_management_confirmation: str | None = None,
    autopilot_deregistration_confirmation: str | None = None,
    intune_device_delete_confirmation: str | None = None,
    intune_device_delete_wipe: bool = False,
    intune_device_delete_lines: tuple[str, ...] = (),
    delete_users_confirmation_lines: tuple[str, ...] = (),
    shared_mailbox_delegation_confirmation: str | None = None,
) -> list[tuple[str, str | None]]:
    """Return (text, object_name) detail blocks for the scroll area."""
    blocks: list[tuple[str, str | None]] = []
    if plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
        blocks.append(("AUTOPILOT DEREGISTRATION", None))
        blocks.append(
            (
                f"{plan.eligible_target_count} registrations will be removed.",
                None,
            )
        )
        blocks.append(
            ("This does not delete Intune or Entra records.", None)
        )
        blocks.append(
            (
                "Microsoft Intune correlation was rechecked before this preview.",
                None,
            )
        )
        if autopilot_deregistration_confirmation:
            blocks.append((autopilot_deregistration_confirmation, None))
    elif plan.action_id == ACTION_DELETE_INTUNE_DEVICES:
        heading = (
            "INTUNE DEVICE DELETE — WIPE EFFECT"
            if intune_device_delete_wipe
            else "INTUNE DEVICE DELETE"
        )
        blocks.append((heading, None))
        for line in intune_device_delete_lines:
            object_name = (
                "DestructiveWarning"
                if intune_device_delete_wipe and "FACTORY RESET" in line
                else None
            )
            blocks.append((line, object_name))
        if intune_device_delete_confirmation:
            blocks.append((intune_device_delete_confirmation, None))
    elif plan.action_id == ACTION_DELETE_USERS:
        for line in delete_users_confirmation_lines:
            object_name = "DestructiveWarning" if line.startswith("RECOVERABLE") else None
            blocks.append((line, object_name))
    elif plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
        if shared_mailbox_delegation_confirmation:
            blocks.append((shared_mailbox_delegation_confirmation, None))
    elif offboarding_confirmation:
        blocks.append((offboarding_confirmation, None))
    elif group_copy_confirmation:
        blocks.append((group_copy_confirmation, None))
    elif group_management_confirmation:
        blocks.append((group_management_confirmation, None))
    elif access_package_management_confirmation:
        blocks.append((access_package_management_confirmation, None))
    elif plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
        blocks.append(
            (
                "This action grants direct group memberships to the target user "
                "in Microsoft Entra ID.",
                None,
            )
        )
    else:
        blocks.append(
            (
                "This will change live Microsoft 365 state for the selected users.",
                None,
            )
        )
    warnings = _plan_warnings(plan)
    if warnings:
        blocks.append(("\n".join(warnings), None))
    return blocks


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
        delete_users_confirmation_lines: tuple[str, ...] = (),
        shared_mailbox_delegation_confirmation: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Confirm action")
        apply_confirm_dialog_geometry(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)

        header = QFrame()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(4)
        header_layout.addWidget(QLabel(f"Action: {plan.action_label}"))
        header_layout.addWidget(QLabel(f"Targets: {plan.eligible_target_count}"))
        header_layout.addWidget(QLabel(f"Tenant: {plan.tenant_id}"))
        header_layout.addWidget(
            QLabel(
                f"Operator: {plan.operator.display_name} "
                f"({plan.operator.user_principal_name})"
            )
        )
        outer.addWidget(header)

        self._details_scroll = QScrollArea()
        self._details_scroll.setObjectName("ConfirmActionDetailsScroll")
        self._details_scroll.setWidgetResizable(True)
        self._details_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._details_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._details_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        details_host = QWidget()
        details_layout = QVBoxLayout(details_host)
        details_layout.setContentsMargins(0, 0, 8, 0)
        details_layout.setSpacing(8)
        for text, object_name in _confirm_detail_paragraphs(
            plan,
            offboarding_confirmation=offboarding_confirmation,
            group_copy_confirmation=group_copy_confirmation,
            group_management_confirmation=group_management_confirmation,
            access_package_management_confirmation=access_package_management_confirmation,
            autopilot_deregistration_confirmation=autopilot_deregistration_confirmation,
            intune_device_delete_confirmation=intune_device_delete_confirmation,
            intune_device_delete_wipe=intune_device_delete_wipe,
            intune_device_delete_lines=intune_device_delete_lines,
            delete_users_confirmation_lines=delete_users_confirmation_lines,
            shared_mailbox_delegation_confirmation=shared_mailbox_delegation_confirmation,
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            if object_name:
                label.setObjectName(object_name)
            details_layout.addWidget(label)
        details_layout.addStretch(1)
        self._details_scroll.setWidget(details_host)
        outer.addWidget(self._details_scroll, 1)

        footer = QFrame()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(8)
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
        elif plan.action_id == ACTION_DELETE_USERS:
            confirm_token = delete_users_confirm_token(plan)
            case_sensitive = True
        if confirm_token is not None:
            footer_layout.addWidget(QLabel(f"Type {confirm_token} to confirm:"))
            self._typed = QLineEdit()
            footer_layout.addWidget(self._typed)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.Cancel
        )
        if confirm_token is not None:
            buttons.button(QDialogButtonBox.StandardButton.Yes).setText("Execute")
            buttons.button(QDialogButtonBox.StandardButton.Yes).setEnabled(False)

            def _typed_matches(
                text: str,
                token: str = confirm_token,
                exact: bool = case_sensitive,
            ) -> bool:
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
            ACTION_DELETE_USERS,
        }:
            execute.setObjectName("DestructiveAction")
        else:
            execute.setObjectName("PrimaryAction")
        execute.style().unpolish(execute)
        execute.style().polish(execute)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer_layout.addWidget(buttons)
        outer.addWidget(footer)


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
