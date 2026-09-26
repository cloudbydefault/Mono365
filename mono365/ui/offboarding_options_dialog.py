"""Offboarding options before Action Center preview."""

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
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    OffboardingInventory,
)
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession


class OffboardingOptionsDialog(QDialog):
    def __init__(
        self,
        targets: tuple[ActionPlanTarget, ...],
        inventory: OffboardingInventory,
        session: GraphSession,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Offboard users")
        self.resize(1000, 650)
        self.setMinimumSize(880, 560)
        self._eligible = tuple(
            item for item in targets if item.eligibility is TargetEligibility.ELIGIBLE
        )
        self._inventory = inventory
        self._granted = session.granted_capabilities
        self._accepted_options: OffboardingOptions | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        scroll = QScrollArea()
        scroll.setObjectName("SettingsScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("PageScrollContent")
        layout = QVBoxLayout(content)
        layout.setSpacing(14)

        layout.addWidget(QLabel("Selected user(s)"))
        user_list = QPlainTextEdit()
        user_list.setReadOnly(True)
        user_list.setMaximumHeight(110)
        user_list.setMinimumHeight(60)
        lines = []
        for item in self._eligible:
            target = item.target
            lines.append(f"{target.display_name or '—'} — {target.user_principal_name or '—'}")
        user_list.setPlainText("\n".join(lines) or "—")
        layout.addWidget(user_list)

        core = QGroupBox("Core security")
        core_layout = QVBoxLayout(core)
        self._disable = QCheckBox("Disable account")
        self._disable.setChecked(True)
        self._disable.setEnabled(False)
        core_layout.addWidget(self._disable)
        core_layout.addWidget(_muted("Required for Offboarding."))
        self._revoke = QCheckBox("Revoke sign-in sessions")
        self._revoke.setChecked(True)
        self._revoke.setEnabled(False)
        core_layout.addWidget(self._revoke)
        core_layout.addWidget(_muted("Required for Member users."))
        layout.addWidget(core)

        removable, protected = _group_counts(inventory)
        direct, inherited = _license_counts(inventory)

        access = QGroupBox("Access cleanup")
        access_layout = QVBoxLayout(access)
        self._groups = QCheckBox("Remove removable direct group memberships")
        self._groups.setText(
            f"Remove removable direct group memberships\n{removable} removable · {protected} protected"
        )
        self._licenses = QCheckBox("Remove directly assigned licenses")
        self._licenses.setText(
            f"Remove directly assigned licenses\n{direct} direct · {inherited} group-inherited"
        )
        access_layout.addWidget(self._groups)
        self._groups_reason = _muted("")
        self._groups_reason.hide()
        access_layout.addWidget(self._groups_reason)
        access_layout.addWidget(self._licenses)
        self._licenses_reason = _muted("")
        self._licenses_reason.hide()
        access_layout.addWidget(self._licenses_reason)
        layout.addWidget(access)

        self._apply_capability_gates()

        details = QGroupBox("Discovery details")
        tabs = QTabWidget()
        tabs.addTab(_groups_table(inventory), "Groups")
        tabs.addTab(_licenses_table(inventory), "Licenses")
        details_layout = QVBoxLayout(details)
        details_layout.addWidget(tabs)
        layout.addWidget(details)
        layout.addStretch(0)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Continue to preview")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    @property
    def options(self) -> OffboardingOptions | None:
        return self._accepted_options

    def _apply_capability_gates(self) -> None:
        groups_ok, groups_reason = _group_cleanup_gate(self._inventory, self._granted)
        if not groups_ok:
            self._groups.setEnabled(False)
            self._groups.setToolTip(groups_reason)
            self._groups_reason.setText(groups_reason)
            self._groups_reason.show()
        licenses_ok, licenses_reason = _license_cleanup_gate(
            self._inventory, self._granted
        )
        if not licenses_ok:
            self._licenses.setEnabled(False)
            self._licenses.setToolTip(licenses_reason)
            self._licenses_reason.setText(licenses_reason)
            self._licenses_reason.show()

    def _accept(self) -> None:
        self._accepted_options = OffboardingOptions(
            disable_account=True,
            revoke_sessions=True,
            remove_direct_groups=self._groups.isChecked(),
            remove_direct_licenses=self._licenses.isChecked(),
        )
        self.accept()


def _group_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.groups_cleanup_allowed():
        return False, "Group discovery was incomplete; group cleanup is disabled."
    if GraphCapability.GROUP_MEMBERS_READ not in granted:
        return False, "Group membership read permission is not available."
    if GraphCapability.GROUPS_READ not in granted:
        return False, "Group metadata read permission is not available."
    if GraphCapability.GROUP_MEMBERS_READWRITE not in granted:
        return False, "Group removal permission is not available."
    return True, ""


def _license_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.licenses_cleanup_allowed():
        return False, "License discovery was incomplete; license cleanup is disabled."
    if GraphCapability.LICENSE_ASSIGNMENT_READWRITE not in granted:
        return False, "License removal permission is not available."
    return True, ""


def _muted(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setWordWrap(True)
    return label


def _group_counts(inventory: OffboardingInventory) -> tuple[int, int]:
    removable = sum(entry.removable_group_count for entry in inventory.users)
    protected = sum(entry.protected_group_count for entry in inventory.users)
    return removable, protected


def _license_counts(inventory: OffboardingInventory) -> tuple[int, int]:
    direct = sum(entry.direct_license_count for entry in inventory.users)
    inherited = sum(entry.inherited_license_count for entry in inventory.users)
    return direct, inherited


def _groups_table(inventory: OffboardingInventory) -> QTableWidget:
    rows = []
    for user in inventory.users:
        for group in user.groups:
            action = (
                "Remove if selected"
                if group.action is GroupMembershipAction.REMOVABLE
                else "Preserve"
            )
            rows.append(
                (
                    user.display_name,
                    group.display_name,
                    group.status_label or "—",
                    action,
                )
            )
    table = QTableWidget(len(rows), 4)
    table.setHorizontalHeaderLabels(("User", "Group", "Type/status", "Action"))
    table.verticalHeader().setVisible(False)
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            table.setItem(row, col, QTableWidgetItem(value))
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _licenses_table(inventory: OffboardingInventory) -> QTableWidget:
    rows = []
    for user in inventory.users:
        for license_item in user.licenses:
            rows.append(
                (
                    user.display_name,
                    license_item.display_name,
                    license_item.assignment,
                    license_item.action,
                )
            )
    table = QTableWidget(len(rows), 4)
    table.setHorizontalHeaderLabels(("User", "SKU", "Assignment", "Action"))
    table.verticalHeader().setVisible(False)
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            table.setItem(row, col, QTableWidgetItem(value))
    table.horizontalHeader().setStretchLastSection(True)
    return table
