"""Autopilot assignment — devices → target user workflow (read-only)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.autopilot_assignment import device_is_unassigned
from mono365.graph.models import LiveAutopilotDevice, LiveUser
from mono365.ui.autopilot_assignment_state import (
    LIVE_AUTOPILOT_USER_SEARCH_DEBOUNCE_MS,
    AutopilotAssignmentController,
    AutopilotInventoryPayload,
    AutopilotScopePayload,
    AutopilotUserSearchPayload,
)

WORKFLOW_PAGE_DEVICES = 0
WORKFLOW_PAGE_USER = 1

_AUTOPILOT_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_TABLE_MIN_HEIGHT = 330


class _WorkflowStepIndicator(QWidget):
    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: list[QLabel] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(20)
        for text in (
            "1 · Autopilot devices",
            "2 · Target user",
            "3 · Review",
        ):
            label = QLabel(text)
            self._labels.append(label)
            row.addWidget(label)
        row.addStretch()
        self.set_active(WORKFLOW_PAGE_DEVICES)

    def set_active(self, index: int) -> None:
        for step_index, label in enumerate(self._labels):
            name = (
                "WorkflowStepActive"
                if step_index == index
                else "WorkflowStepInactive"
            )
            label.setObjectName(name)
            label.style().unpolish(label)
            label.style().polish(label)


def _format_serial_summary(serials: tuple[str, ...]) -> str:
    labels = [serial or "—" for serial in serials]
    if not labels:
        return ""
    if len(labels) <= 3:
        return " · ".join(labels)
    extra = len(labels) - 3
    return f"{labels[0]} · {labels[1]} · {labels[2]} · +{extra} more"


def _device_matches_query(device: LiveAutopilotDevice, query: str) -> bool:
    needle = query.strip().casefold()
    if not needle:
        return True
    haystacks = (
        device.serial_number,
        device.model,
        device.manufacturer,
        device.user_principal_name,
        device.group_tag,
        device.addressable_user_name,
        device.display_name,
    )
    return any(
        value and needle in value.casefold()
        for value in haystacks
    )


def _device_tooltip(device: LiveAutopilotDevice) -> str:
    return (
        f"Autopilot ID: {device.id}\n"
        f"Entra device ID: {device.azure_ad_device_id or '—'}\n"
        f"Managed device ID: {device.managed_device_id or '—'}\n"
        f"Addressable user name: {device.addressable_user_name or '—'}\n"
        f"Last contacted: {device.last_contacted_date_time or '—'}"
    )


def _user_selectable(user: LiveUser) -> bool:
    if not (user.id or "").strip():
        return False
    if not (user.user_principal_name or "").strip():
        return False
    if not (user.display_name or "").strip():
        return False
    if user.account_enabled is False:
        return False
    return True


class AutopilotAssignmentView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._controller: AutopilotAssignmentController | None = None
        self._graph_connected = False
        self._autopilot_read = False
        self._users_read = False

        self._inventory: tuple[LiveAutopilotDevice, ...] = ()
        self._selected_order: list[str] = []
        self._selected_serials: dict[str, str] = {}
        self._selected_user: LiveUser | None = None
        self._prepared_scope: AutopilotScopePayload | None = None
        self._populating_devices = False
        self._populating_users = False

        self._workflow_stack = QStackedWidget()
        self._devices_page = QWidget()
        self._user_page = QWidget()
        self._workflow_stack.addWidget(self._devices_page)
        self._workflow_stack.addWidget(self._user_page)
        self._step_indicator = _WorkflowStepIndicator()

        self._build_devices_page()
        self._build_user_page()

        back_hub = QPushButton("← Devices")
        back_hub.clicked.connect(self.back_requested.emit)
        top = QHBoxLayout()
        top.addStretch()
        top.addWidget(back_hub)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.addLayout(top)
        layout.addWidget(self._step_indicator)
        layout.addWidget(self._workflow_stack, 1)

    @property
    def workflow_page(self) -> int:
        return self._workflow_stack.currentIndex()

    def bind_services(self, controller: AutopilotAssignmentController) -> None:
        self._controller = controller
        controller.inventory_completed.connect(self._inventory_completed)
        controller.inventory_failed.connect(self._inventory_failed)
        controller.user_search_completed.connect(self._user_search_completed)
        controller.user_search_failed.connect(self._user_search_failed)
        controller.scope_completed.connect(self._scope_completed)
        controller.scope_failed.connect(self._scope_failed)

    def show_devices_page(self) -> None:
        self._workflow_stack.setCurrentIndex(WORKFLOW_PAGE_DEVICES)
        self._step_indicator.set_active(WORKFLOW_PAGE_DEVICES)
        self._update_devices_footer()

    def show_user_page(self) -> None:
        self._workflow_stack.setCurrentIndex(WORKFLOW_PAGE_USER)
        self._step_indicator.set_active(WORKFLOW_PAGE_USER)
        self._update_user_header()
        self._update_user_footer()
        self._maybe_prepare_scope()

    def focus_device_search(self) -> None:
        self.show_devices_page()
        if self._inventory:
            self._device_search.setFocus()

    def on_page_hidden(self) -> None:
        self._user_debounce.stop()
        if self._controller is not None:
            self._controller.invalidate_pending()

    def set_graph_policy(
        self,
        *,
        connected: bool,
        autopilot_read: bool,
        users_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        self._graph_connected = connected
        self._autopilot_read = autopilot_read
        self._users_read = users_read
        if not connected or not autopilot_read or not users_read:
            self._user_debounce.stop()
            if self._controller is not None:
                self._controller.invalidate_pending()
            self._reset_workflow_state()
            self.show_devices_page()

    def begin_new_operation(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._user_debounce.stop()
        self._reset_workflow_state()
        self.show_devices_page()

    def _reset_workflow_state(self) -> None:
        self._inventory = ()
        self._selected_order.clear()
        self._selected_serials.clear()
        self._selected_user = None
        self._prepared_scope = None
        self._device_search.clear()
        self._user_search.clear()
        self._user_table.setRowCount(0)
        self._device_table.setRowCount(0)
        self._unassigned_only.setChecked(True)
        self._device_status.setText("Connect to Microsoft Graph to load Autopilot devices.")

    def _build_devices_page(self) -> None:
        title = QLabel("Autopilot assignment")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Select one or more Windows Autopilot devices, then choose the target user."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        self._device_search = QLineEdit()
        self._device_search.setPlaceholderText(
            "Search serial, model, manufacturer, assigned user, group tag…"
        )
        self._unassigned_only = QCheckBox("Show unassigned devices only")
        self._unassigned_only.setChecked(True)
        self._device_status = QLabel("Loading Autopilot devices…")
        self._device_status.setObjectName("Muted")
        self._device_status.setWordWrap(True)

        self._device_table = QTableWidget(0, 7)
        self._device_table.setHorizontalHeaderLabels(
            [
                "Select",
                "Serial number",
                "Manufacturer",
                "Model",
                "Assigned user",
                "Enrollment",
                "Group tag",
            ]
        )
        self._device_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._device_table.itemChanged.connect(self._on_device_item_changed)
        header = self._device_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self._device_table.setMinimumHeight(_TABLE_MIN_HEIGHT)
        self._device_table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._devices_selected_label = QLabel("0 devices selected")
        self._devices_selected_label.setObjectName("Muted")
        self._continue_devices = QPushButton("Continue with 0 device(s) →")
        self._continue_devices.setEnabled(False)
        self._continue_devices.clicked.connect(self._continue_to_user)

        self._device_search.textChanged.connect(self._refresh_device_table)
        self._unassigned_only.toggled.connect(self._refresh_device_table)

        footer = QHBoxLayout()
        footer.addWidget(self._devices_selected_label)
        footer.addStretch()
        footer.addWidget(self._continue_devices)

        layout = QVBoxLayout(self._devices_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self._device_search)
        layout.addWidget(self._unassigned_only)
        layout.addWidget(self._device_status)
        layout.addWidget(self._device_table, 1)
        layout.addLayout(footer)

    def _build_user_page(self) -> None:
        title = QLabel("Target user")
        title.setObjectName("PageTitle")
        self._user_device_count = QLabel("")
        self._user_device_serials = QLabel("")
        self._user_device_serials.setObjectName("Muted")
        self._user_device_serials.setWordWrap(True)
        change_devices = QPushButton("← Change devices")
        change_devices.clicked.connect(self.show_devices_page)

        self._user_search = QLineEdit()
        self._user_search.setPlaceholderText("Search display name or UPN…")
        self._user_debounce = QTimer(self)
        self._user_debounce.setSingleShot(True)
        self._user_debounce.timeout.connect(self._flush_user_search)
        self._user_search.textEdited.connect(self._on_user_query_edited)

        self._reassign_warning = QLabel("")
        self._reassign_warning.setObjectName("Muted")
        self._reassign_warning.setWordWrap(True)

        self._user_table = QTableWidget(0, 6)
        self._user_table.setHorizontalHeaderLabels(
            ["Select", "Display name", "User principal name", "Mail", "Account", "Type"]
        )
        self._user_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._user_table.itemChanged.connect(self._on_user_item_changed)
        uheader = self._user_table.horizontalHeader()
        uheader.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        uheader.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        uheader.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        uheader.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        uheader.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        uheader.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self._user_table.setMinimumHeight(_TABLE_MIN_HEIGHT)
        self._user_table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._user_target_status = QLabel("Select one target user.")
        self._user_target_status.setObjectName("Muted")
        self._user_classification = QLabel("")
        self._user_classification.setObjectName("Muted")
        self._user_classification.setWordWrap(True)

        back_devices = QPushButton("← Devices")
        back_devices.clicked.connect(self.show_devices_page)
        self._user_footer_summary = QLabel("")
        self._user_footer_summary.setObjectName("Muted")
        self._review_button = QPushButton("Review in Action Center →")
        self._review_button.setEnabled(False)
        self._review_button.setToolTip(
            "Action Center execution will be enabled after assignment safety wiring."
        )

        footer = QHBoxLayout()
        footer.addWidget(back_devices)
        footer.addStretch()
        footer.addWidget(self._user_footer_summary)
        footer.addWidget(self._review_button)

        layout = QVBoxLayout(self._user_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title)
        layout.addWidget(self._user_device_count)
        layout.addWidget(self._user_device_serials)
        layout.addWidget(change_devices, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._user_search)
        layout.addWidget(self._reassign_warning)
        layout.addWidget(self._user_table, 1)
        layout.addWidget(self._user_target_status)
        layout.addWidget(self._user_classification)
        layout.addLayout(footer)

    def begin_inventory_load(self) -> None:
        if self._controller is None:
            self._device_status.setText(
                "Connect to Microsoft Graph to load Autopilot devices."
            )
            return
        if not self._graph_connected or not self._autopilot_read:
            self._device_status.setText(
                "Autopilot device read permission is required to load inventory."
            )
            return
        self._device_status.setText("Loading Autopilot devices…")
        try:
            self._controller.load_inventory()
        except ValueError as error:
            self._device_status.setText(str(error))

    def _inventory_completed(self, payload: object) -> None:
        if not isinstance(payload, AutopilotInventoryPayload):
            return
        self._inventory = payload.devices
        count = len(self._inventory)
        self._device_status.setText(f"{count} Autopilot devices loaded.")
        self._refresh_device_table()
        self._device_search.setFocus()

    def _inventory_failed(self, message: str) -> None:
        self._inventory = ()
        self._device_table.setRowCount(0)
        self._device_status.setText(message)

    def _visible_devices(self) -> tuple[LiveAutopilotDevice, ...]:
        query = self._device_search.text()
        only_unassigned = self._unassigned_only.isChecked()
        visible: list[LiveAutopilotDevice] = []
        for device in self._inventory:
            if only_unassigned and not device_is_unassigned(device.user_principal_name):
                continue
            if not _device_matches_query(device, query):
                continue
            visible.append(device)
        return tuple(visible)

    def _refresh_device_table(self, *_args) -> None:
        visible = self._visible_devices()
        self._populating_devices = True
        self._device_table.setRowCount(len(visible))
        for row, device in enumerate(visible):
            autopilot_id = device.id
            checked = autopilot_id in self._selected_order
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            )
            check.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            check.setData(_AUTOPILOT_ID_ROLE, autopilot_id)
            self._device_table.setItem(row, 0, check)
            assigned = (device.user_principal_name or "").strip() or "—"
            enrollment = device.enrollment_state or "—"
            values = (
                device.serial_number or "—",
                device.manufacturer or "—",
                device.model or "—",
                assigned,
                enrollment,
                device.group_tag or "—",
            )
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setData(_AUTOPILOT_ID_ROLE, autopilot_id)
                item.setToolTip(_device_tooltip(device))
                if column == 4 and not device_is_unassigned(device.user_principal_name):
                    item.setText(f"Assigned to {assigned}")
                self._device_table.setItem(row, column, item)
        self._populating_devices = False
        self._update_devices_footer()
        self._update_reassign_warning()

    def _on_device_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_devices or item.column() != 0:
            return
        autopilot_id = item.data(_AUTOPILOT_ID_ROLE)
        if not isinstance(autopilot_id, str):
            return
        if item.checkState() is Qt.CheckState.Checked:
            if autopilot_id not in self._selected_order:
                self._selected_order.append(autopilot_id)
                serial = self._serial_for_id(autopilot_id)
                self._selected_serials[autopilot_id] = serial or ""
        else:
            if autopilot_id in self._selected_order:
                self._selected_order.remove(autopilot_id)
            self._selected_serials.pop(autopilot_id, None)
        self._prepared_scope = None
        self._update_devices_footer()
        if self.workflow_page == WORKFLOW_PAGE_USER:
            self._update_user_header()
            self._maybe_prepare_scope()

    def _serial_for_id(self, autopilot_id: str) -> str | None:
        for device in self._inventory:
            if device.id == autopilot_id:
                return device.serial_number
        return self._selected_serials.get(autopilot_id)

    def _update_devices_footer(self) -> None:
        count = len(self._selected_order)
        noun = "device" if count == 1 else "devices"
        self._devices_selected_label.setText(f"{count} {noun} selected")
        self._continue_devices.setText(f"Continue with {count} device(s) →")
        self._continue_devices.setEnabled(count >= 1)

    def _continue_to_user(self) -> None:
        if len(self._selected_order) < 1:
            return
        self.show_user_page()

    def _update_user_header(self) -> None:
        count = len(self._selected_order)
        self._user_device_count.setText(f"{count} devices selected")
        serials = tuple(
            self._selected_serials.get(device_id, "—") for device_id in self._selected_order
        )
        self._user_device_serials.setText(_format_serial_summary(serials))

    def _on_user_query_edited(self, _text: str) -> None:
        self._user_debounce.stop()
        query = self._user_search.text().strip()
        if not query:
            self._user_table.setRowCount(0)
            return
        self._user_debounce.start(LIVE_AUTOPILOT_USER_SEARCH_DEBOUNCE_MS)

    def _flush_user_search(self) -> None:
        if self._controller is None:
            return
        query = self._user_search.text().strip()
        if not query:
            self._user_table.setRowCount(0)
            return
        try:
            self._controller.search_users(query)
        except ValueError as error:
            self._user_target_status.setText(str(error))

    def _user_search_completed(self, payload: object) -> None:
        if not isinstance(payload, AutopilotUserSearchPayload):
            return
        current = self._user_search.text().strip().casefold()
        if payload.query.strip().casefold() != current:
            return
        self._populate_user_table(payload.candidates)

    def _user_search_failed(self, message: str) -> None:
        self._user_target_status.setText(message)

    def _populate_user_table(self, candidates: tuple[LiveUser, ...]) -> None:
        self._populating_users = True
        self._user_table.setRowCount(len(candidates))
        selected_id = self._selected_user.id if self._selected_user else None
        for row, user in enumerate(candidates):
            selectable = _user_selectable(user)
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsUserCheckable
            if selectable:
                flags |= Qt.ItemFlag.ItemIsEnabled
            check.setFlags(flags)
            checked = selectable and selected_id == user.id
            check.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            check.setData(_AUTOPILOT_ID_ROLE, user.id)
            self._user_table.setItem(row, 0, check)
            account = "Disabled" if user.account_enabled is False else "Enabled"
            values = (
                user.display_name or "—",
                user.user_principal_name or "—",
                user.mail or "—",
                account,
                user.user_type or "—",
            )
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setData(_AUTOPILOT_ID_ROLE, user.id)
                if not selectable:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                self._user_table.setItem(row, column, item)
        self._populating_users = False

    def _on_user_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_users or item.column() != 0:
            return
        user_id = item.data(_AUTOPILOT_ID_ROLE)
        if not isinstance(user_id, str):
            return
        if item.checkState() is not Qt.CheckState.Checked:
            return
        user = self._user_for_row(item.row())
        if user is None or not _user_selectable(user):
            item.setCheckState(Qt.CheckState.Unchecked)
            return
        self._selected_user = user
        self._prepared_scope = None
        self._repopulate_user_checks(user_id)
        self._update_user_footer()
        self._update_reassign_warning()
        self._maybe_prepare_scope()

    def _user_for_row(self, row: int) -> LiveUser | None:
        display = self._user_table.item(row, 1)
        upn_item = self._user_table.item(row, 2)
        mail_item = self._user_table.item(row, 3)
        account_item = self._user_table.item(row, 4)
        type_item = self._user_table.item(row, 5)
        check = self._user_table.item(row, 0)
        if check is None:
            return None
        user_id = check.data(_AUTOPILOT_ID_ROLE)
        if not isinstance(user_id, str):
            return None
        account_enabled = account_item.text() != "Disabled" if account_item else True
        return LiveUser(
            id=user_id,
            display_name=display.text() if display else None,
            user_principal_name=upn_item.text() if upn_item else None,
            mail=mail_item.text() if mail_item and mail_item.text() != "—" else None,
            account_enabled=account_enabled,
            user_type=type_item.text() if type_item else None,
        )

    def _repopulate_user_checks(self, selected_id: str) -> None:
        self._populating_users = True
        for row in range(self._user_table.rowCount()):
            check = self._user_table.item(row, 0)
            if check is None:
                continue
            user_id = check.data(_AUTOPILOT_ID_ROLE)
            if user_id == selected_id:
                check.setCheckState(Qt.CheckState.Checked)
            else:
                check.setCheckState(Qt.CheckState.Unchecked)
        self._populating_users = False

    def _update_user_footer(self) -> None:
        device_count = len(self._selected_order)
        if self._selected_user is None:
            self._user_target_status.setText("Select one target user.")
            self._user_classification.setText("")
            self._user_footer_summary.setText(f"{device_count} devices · 0 target users")
            return
        name = self._selected_user.display_name or "—"
        upn = self._selected_user.user_principal_name or "—"
        self._user_target_status.setText(f"Target: {name} · {upn}")
        self._user_footer_summary.setText(
            f"{device_count} devices · 1 target user"
        )
        if self._prepared_scope is not None:
            assign, reassign, no_change = self._prepared_scope.scope.intent_counts()
            parts = [
                f"Assign {assign}",
                f"Reassign {reassign}",
                f"Already assigned {no_change}",
            ]
            self._user_classification.setText(" · ".join(parts))

    def _maybe_prepare_scope(self) -> None:
        if self._controller is None or self._selected_user is None:
            return
        if not self._selected_order:
            return
        expected = {
            device_id: self._selected_serials[device_id]
            for device_id in self._selected_order
            if device_id in self._selected_serials
        }
        try:
            self._controller.prepare_scope(
                selected_autopilot_ids=tuple(self._selected_order),
                selected_user_object_id=self._selected_user.id,
                expected_serial_by_autopilot_id=expected,
            )
        except ValueError as error:
            self._user_classification.setText(str(error))

    def _scope_completed(self, payload: object) -> None:
        if not isinstance(payload, AutopilotScopePayload):
            return
        self._prepared_scope = payload
        self._update_user_footer()

    def _scope_failed(self, message: str) -> None:
        self._prepared_scope = None
        self._user_classification.setText(message)

    def _update_reassign_warning(self) -> None:
        if not self._selected_order:
            self._reassign_warning.setText("")
            return
        reassigned = 0
        for device_id in self._selected_order:
            for device in self._inventory:
                if device.id != device_id:
                    continue
                if not device_is_unassigned(device.user_principal_name):
                    reassigned += 1
                break
        if reassigned:
            self._reassign_warning.setText(
                f"{reassigned} selected device(s) are currently assigned to another user. "
                "Review will show the current and target users before execution."
            )
        else:
            self._reassign_warning.setText("")
