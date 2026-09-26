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

        app_direct = sum(u.direct_enterprise_app_count for u in inventory.users)
        app_inherited = sum(u.inherited_enterprise_app_count for u in inventory.users)
        package_count = sum(len(u.access_packages) for u in inventory.users)
        direct_role_count = sum(len(u.direct_directory_roles) for u in inventory.users)
        eligible_count = sum(len(u.eligible_directory_roles) for u in inventory.users)
        manager_label = _manager_label(inventory)

        org = QGroupBox("Organization")
        org_layout = QVBoxLayout(org)
        self._manager = QCheckBox("Remove manager relationship")
        self._manager.setText(f"Remove manager relationship\nCurrent manager: {manager_label}")
        org_layout.addWidget(self._manager)
        self._manager_reason = _muted("")
        self._manager_reason.hide()
        org_layout.addWidget(self._manager_reason)
        layout.addWidget(org)

        apps_box = QGroupBox("Application access")
        apps_layout = QVBoxLayout(apps_box)
        self._enterprise_apps = QCheckBox("Remove direct Enterprise Application assignments")
        self._enterprise_apps.setText(
            f"Remove direct Enterprise Application assignments\n"
            f"{app_direct} direct · {app_inherited} group-inherited"
        )
        apps_layout.addWidget(self._enterprise_apps)
        self._enterprise_apps_reason = _muted("")
        self._enterprise_apps_reason.hide()
        apps_layout.addWidget(self._enterprise_apps_reason)
        layout.addWidget(apps_box)

        governance = QGroupBox("Identity governance")
        governance_layout = QVBoxLayout(governance)
        self._access_packages = QCheckBox("Remove delivered Access Package assignments")
        self._access_packages.setText(
            f"Remove delivered Access Package assignments\n{package_count} delivered assignments"
        )
        governance_layout.addWidget(self._access_packages)
        self._access_packages_reason = _muted("")
        self._access_packages_reason.hide()
        governance_layout.addWidget(self._access_packages_reason)
        layout.addWidget(governance)

        privileged = QGroupBox("Privileged access")
        privileged_layout = QVBoxLayout(privileged)
        self._direct_roles = QCheckBox("Remove direct active directory roles")
        self._direct_roles.setText(
            f"Remove direct active directory roles\n{direct_role_count} direct roles"
        )
        privileged_layout.addWidget(self._direct_roles)
        self._direct_roles_reason = _muted("")
        self._direct_roles_reason.hide()
        privileged_layout.addWidget(self._direct_roles_reason)
        privileged_layout.addWidget(
            _muted(
                "Removing direct Microsoft Entra roles is a privileged operation and "
                "may remove administrative access immediately."
            )
        )
        self._eligible_roles = QCheckBox("Remove eligible/PIM directory roles")
        self._eligible_roles.setText(
            f"Remove eligible/PIM directory roles\n{eligible_count} eligible assignments"
        )
        privileged_layout.addWidget(self._eligible_roles)
        self._eligible_roles_reason = _muted("")
        self._eligible_roles_reason.hide()
        privileged_layout.addWidget(self._eligible_roles_reason)
        layout.addWidget(privileged)

        self._apply_capability_gates()

        details = QGroupBox("Discovery details")
        tabs = QTabWidget()
        tabs.addTab(_groups_table(inventory), "Groups")
        tabs.addTab(_licenses_table(inventory), "Licenses")
        tabs.addTab(_enterprise_apps_table(inventory), "Enterprise Apps")
        tabs.addTab(_access_packages_table(inventory), "Access Packages")
        tabs.addTab(_directory_roles_table(inventory), "Directory Roles")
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
        manager_ok, manager_reason = _manager_cleanup_gate(self._inventory, self._granted)
        if not manager_ok:
            self._manager.setEnabled(False)
            self._manager.setToolTip(manager_reason)
            self._manager_reason.setText(manager_reason)
            self._manager_reason.show()
        apps_ok, apps_reason = _enterprise_apps_cleanup_gate(self._inventory, self._granted)
        app_direct = sum(u.direct_enterprise_app_count for u in self._inventory.users)
        if app_direct == 0:
            self._enterprise_apps.setEnabled(False)
            reason = "No direct Enterprise App assignments to remove."
            self._enterprise_apps.setToolTip(reason)
            self._enterprise_apps_reason.setText(reason)
            self._enterprise_apps_reason.show()
        elif not apps_ok:
            self._enterprise_apps.setEnabled(False)
            self._enterprise_apps.setToolTip(apps_reason)
            self._enterprise_apps_reason.setText(apps_reason)
            self._enterprise_apps_reason.show()
        packages_ok, packages_reason = _access_packages_cleanup_gate(
            self._inventory, self._granted
        )
        if not packages_ok:
            self._access_packages.setEnabled(False)
            self._access_packages.setToolTip(packages_reason)
            self._access_packages_reason.setText(packages_reason)
            self._access_packages_reason.show()
        direct_ok, direct_reason = _direct_roles_cleanup_gate(self._inventory, self._granted)
        if not direct_ok:
            self._direct_roles.setEnabled(False)
            self._direct_roles.setToolTip(direct_reason)
            self._direct_roles_reason.setText(direct_reason)
            self._direct_roles_reason.show()
        eligible_ok, eligible_reason = _eligible_roles_cleanup_gate(
            self._inventory, self._granted
        )
        if not eligible_ok:
            self._eligible_roles.setEnabled(False)
            self._eligible_roles.setToolTip(eligible_reason)
            self._eligible_roles_reason.setText(eligible_reason)
            self._eligible_roles_reason.show()

    def _accept(self) -> None:
        self._accepted_options = OffboardingOptions(
            disable_account=True,
            revoke_sessions=True,
            remove_direct_groups=self._groups.isChecked(),
            remove_direct_licenses=self._licenses.isChecked(),
            remove_manager=self._manager.isChecked(),
            remove_enterprise_app_assignments=self._enterprise_apps.isChecked(),
            remove_access_package_assignments=self._access_packages.isChecked(),
            remove_direct_directory_roles=self._direct_roles.isChecked(),
            remove_eligible_directory_roles=self._eligible_roles.isChecked(),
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


def _manager_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.manager_cleanup_allowed():
        return False, "Manager discovery was incomplete; manager cleanup is disabled."
    if GraphCapability.USER_MANAGER_READWRITE not in granted:
        return False, "User manager removal permission is not available."
    return True, ""


def _enterprise_apps_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.enterprise_apps_cleanup_allowed():
        return False, "Enterprise app discovery was incomplete; app cleanup is disabled."
    if GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE not in granted:
        return False, "Enterprise App assignment permission is not available."
    return True, ""


def _access_packages_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.access_packages_cleanup_allowed():
        return False, "Access Package discovery was incomplete; package cleanup is disabled."
    if GraphCapability.ENTITLEMENT_MANAGEMENT_READ not in granted:
        return False, "Access Package discovery permission is not available."
    if GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE not in granted:
        return False, "Access Package removal permission is not available."
    return True, ""


def _direct_roles_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.direct_roles_cleanup_allowed():
        return False, "Directory role discovery was incomplete; role cleanup is disabled."
    if GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ not in granted:
        return False, "Directory role read permission is not available."
    if GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE not in granted:
        return False, "Directory role removal permission is not available."
    return True, ""


def _eligible_roles_cleanup_gate(
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability],
) -> tuple[bool, str]:
    if not inventory.eligible_roles_cleanup_allowed():
        return False, "PIM eligibility discovery was incomplete; eligibility cleanup is disabled."
    if GraphCapability.ROLE_ELIGIBILITY_READ not in granted:
        return False, "PIM eligibility read permission is not available."
    if GraphCapability.ROLE_ELIGIBILITY_READWRITE not in granted:
        return False, "PIM eligibility removal permission is not available."
    return True, ""


def _manager_label(inventory: OffboardingInventory) -> str:
    for user in inventory.users:
        if user.manager is not None and user.manager.has_manager:
            return user.manager.display_name or user.manager.user_principal_name or "—"
    return "No manager"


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


def _enterprise_apps_table(inventory: OffboardingInventory) -> QTableWidget:
    rows = []
    for user in inventory.users:
        for item in user.enterprise_apps:
            if item.is_direct:
                assignment = "Direct"
                action = "Remove if selected"
            else:
                assignment = "Group inherited"
                action = "Preserve"
            rows.append((user.display_name, item.display_name, assignment, action))
    table = QTableWidget(len(rows), 4)
    table.setHorizontalHeaderLabels(("User", "Application", "Assignment", "Action"))
    table.verticalHeader().setVisible(False)
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            table.setItem(row, col, QTableWidgetItem(value))
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _access_packages_table(inventory: OffboardingInventory) -> QTableWidget:
    rows = []
    for user in inventory.users:
        for item in user.access_packages:
            rows.append((user.display_name, item.display_name, item.state, "Remove if selected"))
    table = QTableWidget(len(rows), 4)
    table.setHorizontalHeaderLabels(("User", "Access Package", "State", "Action"))
    table.verticalHeader().setVisible(False)
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            table.setItem(row, col, QTableWidgetItem(value))
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _directory_roles_table(inventory: OffboardingInventory) -> QTableWidget:
    rows = []
    for user in inventory.users:
        for item in user.direct_directory_roles:
            rows.append(
                (
                    user.display_name,
                    item.display_name,
                    "Active direct",
                    item.directory_scope_id or item.app_scope_id or "—",
                    "Remove if selected",
                )
            )
        for item in user.eligible_directory_roles:
            rows.append(
                (
                    user.display_name,
                    item.display_name,
                    "Eligible (PIM)",
                    item.directory_scope_id or item.app_scope_id or "—",
                    "Remove if selected",
                )
            )
    table = QTableWidget(len(rows), 5)
    table.setHorizontalHeaderLabels(("User", "Role", "Assignment", "Scope", "Action"))
    table.verticalHeader().setVisible(False)
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            table.setItem(row, col, QTableWidgetItem(value))
    table.horizontalHeader().setStretchLastSection(True)
    return table
