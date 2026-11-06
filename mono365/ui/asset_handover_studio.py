"""Asset Handover studio — Supply, Return, History, signatures, and PDF."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mono365.asset_handover.accessories import build_accessory_drafts
from mono365.asset_handover.catalog import OTHER_ACCESSORY, PREDEFINED_ACCESSORIES
from mono365.asset_handover.models import (
    AlreadyReturnedError,
    EmployeeSnapshot,
    HandoverDraft,
    HandoverItemDraft,
    HandoverValidationError,
    OutstandingAsset,
    RETURN,
    SUPPLY,
)
from mono365.asset_handover.outstanding import outstanding_assets, outstanding_summaries
from mono365.asset_handover.service import (
    AssetHandoverService,
    DocumentGenerationError,
    employee_from_live_user,
    item_accessory,
    item_from_intune_device,
    item_manual,
    review_text,
)
from mono365.asset_handover.signatures import (
    load_technician_signature,
    save_technician_signature,
)
from mono365.graph.models import LiveManagedDevice, LiveUser
from mono365.ui.table_column_layout import attach_table_column_layout, uniform_data_columns
from mono365.ui.workflow_lifecycle import WorkflowOperationScope
from mono365.ui.asset_handover_state import (
    LIVE_HANDOVER_SEARCH_DEBOUNCE_MS,
    LIVE_HANDOVER_SEARCH_MIN_CHARS,
    AssetHandoverSearchController,
)
from mono365.ui.asset_handover_geometry import apply_asset_handover_initial_geometry
from mono365.ui.signature_pad import SignaturePad
from mono365.ui.widgets import PageHeader, WorkflowStepper

PAGE_EMPLOYEE = 0
PAGE_ASSETS = 1
PAGE_DETAILS = 2
PAGE_SIGNATURES = 3
PAGE_REVIEW = 4
PAGE_RESULT = 5

_STATUS_HINT = (
    "Track equipment supplied to and returned by users, with signed PDF records."
)


class AssetHandoverStudio(QDialog):
    def __init__(
        self,
        service: AssetHandoverService,
        *,
        graph=None,
        handover_dir=None,
        tenant_id: str | None = None,
        operator_object_id: str | None = None,
        operator_upn: str | None = None,
        operator_display_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Asset Handover")
        apply_asset_handover_initial_geometry(self, parent)
        self._service = service
        self._handover_dir = handover_dir
        self._tenant_id = tenant_id
        self._operator_object_id = operator_object_id
        self._operator_upn = operator_upn
        self._operator_display_name = operator_display_name
        self._search = AssetHandoverSearchController(graph, parent=self)
        self._mode = SUPPLY
        self._employee = EmployeeSnapshot(display_name="")
        self._selected_items: list[HandoverItemDraft] = []
        self._device_hits: tuple[LiveManagedDevice, ...] = ()
        self._user_hits: tuple[LiveUser, ...] = ()
        self._outstanding: tuple[OutstandingAsset, ...] = ()
        self._last_event = None
        self._graph_manual_fallback = graph is None
        self._operation = WorkflowOperationScope()
        self._pending_user_search = 0
        self._pending_device_search = 0

        title = PageHeader(
            "Asset Handover",
            "Supply, return, and signed PDF custody records.",
        )
        self._mode_supply = QPushButton("Supply")
        self._mode_return = QPushButton("Return")
        self._mode_history = QPushButton("History")
        for button in (self._mode_supply, self._mode_return, self._mode_history):
            button.setCheckable(True)
        self._mode_supply.setChecked(True)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self._mode_supply)
        self._mode_group.addButton(self._mode_return)
        self._mode_group.addButton(self._mode_history)
        self._mode_supply.clicked.connect(lambda: self.set_mode(SUPPLY))
        self._mode_return.clicked.connect(lambda: self.set_mode(RETURN))
        self._mode_history.clicked.connect(self._show_history)
        mode_row = QHBoxLayout()
        mode_row.addWidget(self._mode_supply)
        mode_row.addWidget(self._mode_return)
        mode_row.addWidget(self._mode_history)
        mode_row.addStretch()

        self._status = QLabel(_STATUS_HINT)
        self._status.setObjectName("Muted")
        self._status.setWordWrap(True)

        self._steps = WorkflowStepper(
            (
                "1 · Employee",
                "2 · Assets",
                "3 · Details",
                "4 · Signatures",
                "5 · Review",
            )
        )
        self._workspace = QStackedWidget()
        self._wizard = QStackedWidget()
        self._wizard.addWidget(self._scrollable_page(self._build_employee_page()))
        self._wizard.addWidget(self._scrollable_page(self._build_assets_page()))
        self._wizard.addWidget(self._scrollable_page(self._build_details_page()))
        self._wizard.addWidget(self._scrollable_page(self._build_signatures_page()))
        self._wizard.addWidget(self._scrollable_page(self._build_review_page()))
        self._wizard.addWidget(self._scrollable_page(self._build_result_page()))
        self._history_page = self._scrollable_page(self._build_history_page())
        self._workspace.addWidget(self._wizard)
        self._workspace.addWidget(self._history_page)
        self._workspace.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._back = QPushButton("Back")
        self._next = QPushButton("Continue")
        self._next.setObjectName("PrimaryAction")
        self._save = QPushButton("Save & Generate PDF")
        self._save.setObjectName("PrimaryAction")
        self._close = QPushButton("Close")
        self._back.clicked.connect(self._go_back)
        self._next.clicked.connect(self._go_next)
        self._save.clicked.connect(self._save_and_generate)
        self._close.clicked.connect(self.accept)
        self._save.setVisible(False)
        nav = QHBoxLayout()
        nav.addWidget(self._back)
        nav.addStretch()
        nav.addWidget(self._next)
        nav.addWidget(self._save)
        nav.addWidget(self._close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.addWidget(title)
        layout.addLayout(mode_row)
        layout.addWidget(self._status)
        layout.addWidget(self._steps)
        layout.addWidget(self._workspace, 1)
        layout.addLayout(nav)

        self._user_timer = QTimer(self)
        self._user_timer.setSingleShot(True)
        self._user_timer.setInterval(LIVE_HANDOVER_SEARCH_DEBOUNCE_MS)
        self._user_timer.timeout.connect(self._run_user_search)
        self._device_timer = QTimer(self)
        self._device_timer.setSingleShot(True)
        self._device_timer.setInterval(LIVE_HANDOVER_SEARCH_DEBOUNCE_MS)
        self._device_timer.timeout.connect(self._run_device_search)
        self._search.users_ready.connect(self._on_users_ready)
        self._search.devices_ready.connect(self._on_devices_ready)
        self._search.profile_ready.connect(self._on_profile_ready)
        self._search.failed.connect(self._on_search_failed)
        self._refresh_nav()

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def employee(self) -> EmployeeSnapshot:
        return self._employee

    @property
    def selected_items(self) -> tuple[HandoverItemDraft, ...]:
        return tuple(self._selected_items)

    @property
    def user_pad(self) -> SignaturePad:
        return self._user_pad

    @property
    def it_pad(self) -> SignaturePad:
        return self._it_pad

    def begin_new_operation(self) -> None:
        """Clear the active Supply/Return wizard without touching custody history."""
        self._operation.bump()
        self._user_timer.stop()
        self._device_timer.stop()
        self._search.invalidate_pending()
        self._pending_user_search = 0
        self._pending_device_search = 0
        self._selected_items.clear()
        self._device_hits = ()
        self._user_hits = ()
        self._last_event = None
        self._user_pad.clear()
        self._it_pad.clear()
        self.set_employee(EmployeeSnapshot(display_name=""))
        self.set_mode(SUPPLY)

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._mode_history.setChecked(False)
        if mode == SUPPLY:
            self._mode_supply.setChecked(True)
        else:
            self._mode_return.setChecked(True)
        self._workspace.setCurrentWidget(self._wizard)
        self._user_pad.clear()
        self._refresh_employee_summary()
        self._reload_outstanding()
        self._wizard.setCurrentIndex(PAGE_EMPLOYEE)
        self._reset_status_hint()
        self._refresh_nav()

    def set_employee(self, employee: EmployeeSnapshot) -> None:
        previous_id = self._employee.object_id or self._employee.upn
        self._employee = employee
        new_id = employee.object_id or employee.upn
        if previous_id and new_id and previous_id != new_id:
            self._user_pad.clear()
        self._name_input.setText(employee.display_name)
        self._upn_input.setText(employee.upn or "")
        self._department_input.setText(employee.department or "")
        self._company_input.setText(employee.company or "")
        self._job_input.setText(employee.job_title or "")
        self._object_id_value.setText(employee.object_id or "—")
        self._refresh_employee_summary()
        self._reload_outstanding()

    def add_item(self, item: HandoverItemDraft) -> None:
        self._selected_items.append(item)
        self._refresh_selected()
        self._reset_status_hint()

    def current_draft(self) -> HandoverDraft:
        employee = EmployeeSnapshot(
            display_name=self._name_input.text().strip() or self._employee.display_name,
            upn=self._upn_input.text().strip() or None,
            object_id=self._employee.object_id,
            department=self._department_input.text().strip() or None,
            company=self._company_input.text().strip() or None,
            job_title=self._job_input.text().strip() or None,
            resolved_from_graph=self._employee.resolved_from_graph,
        )
        items = list(self._selected_items)
        unrecorded = self._mode == RETURN and self._unrecorded.isChecked()
        if self._mode == SUPPLY:
            items.extend(self._supply_accessory_drafts())
        elif unrecorded:
            items.extend(self._unrecorded_accessory_drafts())
        comments = self._comments.toPlainText().strip()
        return HandoverDraft(
            event_type=self._mode,
            employee=employee,
            items=tuple(items),
            comments=comments,
            tenant_id=self._tenant_id,
            operator_object_id=self._operator_object_id,
            operator_upn=self._operator_upn,
            operator_display_name=self._operator_display_name,
            return_without_supply=unrecorded,
            user_signature_kind=self._user_pad.signature_kind(),
            it_signature_kind=self._it_pad.signature_kind(),
        )

    def _scrollable_page(self, page: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        return scroll

    def _build_employee_page(self) -> QWidget:
        page = QWidget()
        self._employee_search = QLineEdit()
        self._employee_search.setPlaceholderText("Search live users by name or UPN…")
        self._employee_search.setObjectName("EmployeeSearch")
        self._employee_search.textChanged.connect(self._on_employee_query)
        self._user_results = QListWidget()
        self._user_results.setMinimumHeight(72)
        self._user_results.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self._user_results.itemClicked.connect(self._on_user_clicked)
        self._employee_summary = QLabel("No employee selected.")
        self._employee_summary.setWordWrap(True)
        self._name_input = QLineEdit()
        self._upn_input = QLineEdit()
        self._department_input = QLineEdit()
        self._company_input = QLineEdit()
        self._job_input = QLineEdit()
        self._object_id_value = QLabel("—")
        self._object_id_value.setObjectName("Muted")
        form = QFormLayout()
        form.addRow("Display name", self._name_input)
        form.addRow("UPN", self._upn_input)
        form.addRow("Department", self._department_input)
        form.addRow("Company", self._company_input)
        form.addRow("Job title", self._job_input)
        form.addRow("Object ID", self._object_id_value)
        hint = QLabel(
            "Live Graph fields are filled after selection. Manual fallback is "
            "available when Graph is unavailable."
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Employee"))
        layout.addWidget(self._employee_search)
        layout.addWidget(self._user_results, 1)
        layout.addWidget(self._employee_summary)
        layout.addLayout(form)
        layout.addWidget(hint)
        return page

    def _build_assets_page(self) -> QWidget:
        page = QWidget()
        self._asset_stack = QStackedWidget()
        self._asset_stack.addWidget(self._build_supply_assets())
        self._asset_stack.addWidget(self._build_return_assets())
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._asset_stack)
        return page

    def _build_supply_assets(self) -> QWidget:
        page = QWidget()
        self._device_search = QLineEdit()
        self._device_search.setPlaceholderText(
            "Search Intune by device name, serial, model, or assigned UPN…"
        )
        self._device_search.setObjectName("DeviceSearch")
        self._device_search.textChanged.connect(self._on_device_query)
        self._device_table = QTableWidget(0, 7)
        self._device_table.setHorizontalHeaderLabels(
            (
                "Device name",
                "Serial",
                "Manufacturer",
                "Model",
                "OS",
                "Ownership",
                "Assigned user",
            )
        )
        self._device_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._device_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        attach_table_column_layout(
            self._device_table,
            settings_key="studios.asset_handover.devices",
            columns=uniform_data_columns(7, default_width=120),
        )
        add_selected = QPushButton("Add selected devices")
        add_selected.clicked.connect(self._add_selected_devices)
        selected_box = QGroupBox("Selected assets")
        self._selected_list = QListWidget()
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self._remove_selected_asset)
        selected_layout = QVBoxLayout(selected_box)
        selected_layout.addWidget(self._selected_list)
        selected_layout.addWidget(remove)

        manual_box = QGroupBox("Add manual asset")
        self._manual_type = QLineEdit()
        self._manual_type.setPlaceholderText("Monitor, docking station, phone, badge, YubiKey…")
        self._manual_type.textChanged.connect(self._on_manual_type_changed)
        self._manual_serial = QLineEdit()
        self._manual_serial.setPlaceholderText("Asset tag / serial")
        self._manual_description = QLineEdit()
        self._manual_description.setPlaceholderText("Description")
        add_manual = QPushButton("Add manual asset")
        add_manual.setObjectName("AddManualAsset")
        add_manual.clicked.connect(self._add_manual_asset)
        manual_form = QFormLayout(manual_box)
        manual_form.addRow("Asset type", self._manual_type)
        manual_form.addRow("Asset tag / serial", self._manual_serial)
        manual_form.addRow("Description", self._manual_description)
        manual_form.addRow(add_manual)

        splitter = QSplitter()
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(self._device_search)
        left_layout.addWidget(self._device_table, 1)
        left_layout.addWidget(add_selected)
        splitter.addWidget(left)
        splitter.addWidget(selected_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        layout = QVBoxLayout(page)
        layout.addWidget(splitter, 1)
        layout.addWidget(manual_box)
        return page

    def _build_return_assets(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Outstanding assets")
        heading.setObjectName("PanelValue")
        self._outstanding_table = QTableWidget(0, 6)
        self._outstanding_table.setHorizontalHeaderLabels(
            (
                "Return",
                "Item",
                "Serial / tag",
                "Supplied",
                "Outstanding",
                "Return qty",
            )
        )
        self._outstanding_table.itemChanged.connect(self._on_outstanding_item_changed)
        attach_table_column_layout(
            self._outstanding_table,
            settings_key="studios.asset_handover.outstanding",
            columns=uniform_data_columns(6, default_width=120),
        )
        self._unrecorded = QCheckBox("Return without recorded supply")
        self._unrecorded.setObjectName("UnrecordedReturn")
        self._unrecorded.toggled.connect(self._toggle_unrecorded)
        self._unrecorded_box = QGroupBox("Unrecorded return item")
        self._unrecorded_name = QLineEdit()
        self._unrecorded_serial = QLineEdit()
        add_unrecorded = QPushButton("Add unrecorded item")
        add_unrecorded.clicked.connect(self._add_unrecorded_item)
        self._unrecorded_accessory_rows: list[tuple[QSpinBox, str]] = []
        self._unrecorded_other_text = QLineEdit()
        self._unrecorded_other_text.setPlaceholderText("Other — custom text")
        unrecorded_acc = QGroupBox("Accessories (unrecorded return)")
        self._populate_accessory_qty_rows(
            QVBoxLayout(unrecorded_acc),
            self._unrecorded_accessory_rows,
            self._unrecorded_other_text,
        )
        unrecorded_form = QFormLayout(self._unrecorded_box)
        unrecorded_form.addRow("Item", self._unrecorded_name)
        unrecorded_form.addRow("Serial / tag", self._unrecorded_serial)
        unrecorded_form.addRow(add_unrecorded)
        unrecorded_form.addRow(unrecorded_acc)
        self._unrecorded_box.setEnabled(False)
        self._return_selected = QListWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(heading)
        layout.addWidget(self._outstanding_table, 1)
        layout.addWidget(self._unrecorded)
        layout.addWidget(self._unrecorded_box)
        layout.addWidget(QLabel("Selected for this return"))
        layout.addWidget(self._return_selected)
        return page

    def _build_details_page(self) -> QWidget:
        page = QWidget()
        self._accessory_box = QGroupBox("Materials / accessories")
        acc_layout = QVBoxLayout(self._accessory_box)
        self._accessory_rows: list[tuple[QSpinBox, str]] = []
        self._other_text = QLineEdit()
        self._other_text.setPlaceholderText("Other — custom text")
        self._populate_accessory_qty_rows(
            acc_layout,
            self._accessory_rows,
            self._other_text,
        )
        self._comments = QPlainTextEdit()
        self._comments.setPlaceholderText(
            "cosmetic damage, missing charger, laptop supplied without dock…"
        )
        layout = QVBoxLayout(page)
        layout.addWidget(self._accessory_box)
        layout.addWidget(QLabel("Comments"))
        layout.addWidget(self._comments, 1)
        return page

    def _build_signatures_page(self) -> QWidget:
        page = QWidget()
        self._user_pad = SignaturePad("User signature")
        self._it_pad = SignaturePad("IT signature")
        self._save_it = QCheckBox("Save IT signature locally for later")
        self._save_it.setObjectName("SaveItSignature")
        self._use_saved_it = QPushButton("Use saved IT signature")
        self._use_saved_it.setObjectName("UseSavedItSignature")
        self._use_saved_it.clicked.connect(self._apply_saved_it)
        it_tools = QHBoxLayout()
        it_tools.addWidget(self._save_it)
        it_tools.addWidget(self._use_saved_it)
        it_tools.addStretch()
        note = QLabel(
            "The user signature is for this event only and is never reused automatically."
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        layout = QVBoxLayout(page)
        layout.addWidget(self._user_pad)
        layout.addWidget(self._it_pad)
        layout.addLayout(it_tools)
        layout.addWidget(note)
        layout.addStretch()
        return page

    def _build_review_page(self) -> QWidget:
        page = QWidget()
        self._review = QTextBrowser()
        self._review.setObjectName("HandoverReview")
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Review"))
        layout.addWidget(self._review, 1)
        return page

    def _build_result_page(self) -> QWidget:
        page = QWidget()
        self._result = QLabel("Save the record to generate a signed PDF.")
        self._result.setWordWrap(True)
        self._result.setObjectName("HandoverResult")
        self._new_handover = QPushButton("New handover")
        self._new_handover.setObjectName("PrimaryAction")
        self._new_handover.clicked.connect(self.begin_new_operation)
        layout = QVBoxLayout(page)
        layout.addWidget(self._result)
        layout.addWidget(self._new_handover, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        return page

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        self._history_search = QLineEdit()
        self._history_search.setPlaceholderText(
            "Search by employee, UPN, serial, asset tag, device name, or date…"
        )
        self._history_search.setObjectName("HistorySearch")
        self._history_search.textChanged.connect(self._refresh_history)
        self._history_table = QTableWidget(0, 5)
        self._history_table.setHorizontalHeaderLabels(
            ("Date", "Mode", "Employee", "Assets", "PDF")
        )
        attach_table_column_layout(
            self._history_table,
            settings_key="studios.asset_handover.history",
            columns=uniform_data_columns(5, default_width=120),
        )
        self._outstanding_view = QPlainTextEdit()
        self._outstanding_view.setReadOnly(True)
        self._outstanding_view.setObjectName("OutstandingView")
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("History / custody"))
        layout.addWidget(self._history_search)
        layout.addWidget(self._history_table, 2)
        layout.addWidget(QLabel("Outstanding assets"))
        layout.addWidget(self._outstanding_view, 1)
        return page

    def _show_history(self) -> None:
        self._mode_history.setChecked(True)
        self._workspace.setCurrentWidget(self._history_page)
        self._refresh_history()
        self._back.setEnabled(False)
        self._next.setVisible(False)
        self._save.setVisible(False)

    def _go_back(self) -> None:
        index = self._wizard.currentIndex()
        if index > PAGE_EMPLOYEE:
            self._wizard.setCurrentIndex(index - 1)
            self._sync_asset_stack()
            self._reset_status_hint()
            self._refresh_nav()

    def _go_next(self) -> None:
        index = self._wizard.currentIndex()
        if index == PAGE_EMPLOYEE and not (
            self._name_input.text().strip() or self._employee.display_name.strip()
        ):
            self._status.setText("Select or enter an employee to continue.")
            return
        if index == PAGE_ASSETS:
            self._collect_return_selection()
            if self._mode == RETURN:
                try:
                    preview = self._draft_items_preview()
                except HandoverValidationError as error:
                    self._status.setText(str(error))
                    return
                if not preview:
                    self._status.setText(
                        "Select outstanding assets or add an unrecorded return item."
                    )
                    return
            self._sync_details_for_mode()
        if index == PAGE_DETAILS:
            try:
                preview = self._draft_items_preview()
            except HandoverValidationError as error:
                self._status.setText(str(error))
                return
            if not preview:
                self._status.setText("Add at least one asset or material.")
                return
        if index == PAGE_REVIEW:
            return
        if index < PAGE_REVIEW:
            if index + 1 == PAGE_REVIEW:
                try:
                    self._review.setPlainText(review_text(self.current_draft()))
                except HandoverValidationError as error:
                    self._status.setText(str(error))
                    return
                self._reset_status_hint()
            if index + 1 == PAGE_ASSETS:
                self._sync_asset_stack()
                self._reload_outstanding()
            self._wizard.setCurrentIndex(index + 1)
            self._reset_status_hint()
            self._refresh_nav()

    def _refresh_nav(self) -> None:
        index = self._wizard.currentIndex()
        on_history = self._workspace.currentWidget() is self._history_page
        self._back.setEnabled(not on_history and index > PAGE_EMPLOYEE)
        self._next.setVisible(not on_history and index < PAGE_REVIEW)
        self._save.setVisible(not on_history and index == PAGE_REVIEW)
        if on_history:
            self._steps.hide()
        else:
            self._steps.show()
            self._steps.set_active(min(index, PAGE_REVIEW))

    def _sync_asset_stack(self) -> None:
        self._asset_stack.setCurrentIndex(0 if self._mode == SUPPLY else 1)

    def _sync_details_for_mode(self) -> None:
        self._accessory_box.setVisible(self._mode == SUPPLY)

    def _on_employee_query(self, text: str) -> None:
        if len(text.strip()) < LIVE_HANDOVER_SEARCH_MIN_CHARS:
            return
        self._user_timer.start()

    def _run_user_search(self) -> None:
        query = self._employee_search.text().strip()
        if len(query) < LIVE_HANDOVER_SEARCH_MIN_CHARS:
            return
        self._pending_user_search = self._search.search_users(query)

    def _on_device_query(self, text: str) -> None:
        if len(text.strip()) < LIVE_HANDOVER_SEARCH_MIN_CHARS:
            return
        self._device_timer.start()

    def _run_device_search(self) -> None:
        query = self._device_search.text().strip()
        if len(query) < LIVE_HANDOVER_SEARCH_MIN_CHARS:
            return
        self._pending_device_search = self._search.search_devices(query)

    def _on_users_ready(self, users: object, token: int) -> None:
        if token != self._pending_user_search:
            return
        self._user_hits = tuple(users or ())
        self._user_results.clear()
        for user in self._user_hits:
            label = f"{user.display_name or 'Unknown'}  <{user.user_principal_name or ''}>"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, user.id)
            self._user_results.addItem(item)

    def _on_devices_ready(self, devices: object, token: int) -> None:
        if token != self._pending_device_search:
            return
        self._device_hits = tuple(devices or ())
        self._device_table.setRowCount(len(self._device_hits))
        for row, device in enumerate(self._device_hits):
            os_name = " ".join(
                part
                for part in (device.operating_system, device.os_version)
                if part
            )
            values = (
                device.device_name or "",
                device.serial_number or "",
                device.manufacturer or "",
                device.model or "",
                os_name,
                device.owner_type or "",
                device.user_principal_name or "",
            )
            for column, value in enumerate(values):
                self._device_table.setItem(row, column, QTableWidgetItem(value))

    def _on_profile_ready(self, user: object, _token: int) -> None:
        if isinstance(user, LiveUser):
            self.set_employee(employee_from_live_user(user))

    def _on_search_failed(self, kind: str, message: str) -> None:
        self._graph_manual_fallback = True
        self._status.setText(
            f"{message} Manual fallback fields are available."
        )

    def _on_user_clicked(self, item: QListWidgetItem) -> None:
        object_id = item.data(Qt.ItemDataRole.UserRole)
        match = next((user for user in self._user_hits if user.id == object_id), None)
        if match is None:
            return
        self.set_employee(employee_from_live_user(match))
        self._search.load_profile(match.id)

    def _refresh_employee_summary(self) -> None:
        employee = self._employee
        if not employee.display_name:
            self._employee_summary.setText("No employee selected.")
            return
        lines = [
            employee.display_name,
            employee.upn or "",
            employee.department or "",
            employee.company or "",
            employee.job_title or "",
        ]
        self._employee_summary.setText("\n".join(line for line in lines if line))

    def _add_selected_devices(self) -> None:
        rows = {index.row() for index in self._device_table.selectedIndexes()}
        for row in sorted(rows):
            if 0 <= row < len(self._device_hits):
                self.add_item(item_from_intune_device(self._device_hits[row]))

    def _add_manual_asset(self) -> None:
        asset_type = self._manual_type.text().strip()
        if not asset_type:
            self._status.setText("Enter an asset type for the manual item.")
            return
        self.add_item(
            item_manual(
                asset_type=asset_type,
                serial=self._manual_serial.text().strip() or None,
                description=self._manual_description.text().strip() or None,
            )
        )
        self._reset_status_hint()
        self._manual_type.clear()
        self._manual_serial.clear()
        self._manual_description.clear()

    def _remove_selected_asset(self) -> None:
        row = self._selected_list.currentRow()
        if 0 <= row < len(self._selected_items):
            del self._selected_items[row]
            self._refresh_selected()

    def _refresh_selected(self) -> None:
        self._selected_list.clear()
        self._return_selected.clear()
        for item in self._selected_items:
            label = item.display_name
            if item.serial:
                label += f"  ({item.serial})"
            if item.quantity > 1:
                label = f"{item.quantity} × {label}"
            self._selected_list.addItem(label)
            self._return_selected.addItem(label)

    def _populate_accessory_qty_rows(
        self,
        layout: QVBoxLayout,
        rows: list[tuple[QSpinBox, str]],
        other_text: QLineEdit,
    ) -> None:
        rows.clear()
        for name in PREDEFINED_ACCESSORIES:
            if name == OTHER_ACCESSORY:
                continue
            row = QHBoxLayout()
            label = QLabel(name)
            label.setObjectName(f"AccessoryLabel_{name}")
            qty = QSpinBox()
            qty.setObjectName(f"AccessoryQty_{name}")
            qty.setRange(0, 99)
            qty.setValue(0)
            row.addWidget(label, 1)
            row.addWidget(QLabel("Qty"))
            row.addWidget(qty)
            layout.addLayout(row)
            rows.append((qty, name))
        other_row = QHBoxLayout()
        other_row.addWidget(QLabel(OTHER_ACCESSORY), 1)
        other_qty = QSpinBox()
        other_qty.setObjectName("AccessoryQty_Other")
        other_qty.setRange(0, 99)
        other_qty.setValue(0)
        other_row.addWidget(QLabel("Qty"))
        other_row.addWidget(other_qty)
        other_row.addWidget(other_text, 2)
        layout.addLayout(other_row)
        rows.append((other_qty, OTHER_ACCESSORY))

    def _accessory_quantities(
        self,
        rows: list[tuple[QSpinBox, str]],
    ) -> dict[str, int]:
        return {name: spin.value() for spin, name in rows}

    def _supply_accessory_drafts(self) -> list[HandoverItemDraft]:
        return build_accessory_drafts(
            self._accessory_quantities(self._accessory_rows),
            other_text=self._other_text.text(),
        )

    def _unrecorded_accessory_drafts(self) -> list[HandoverItemDraft]:
        return build_accessory_drafts(
            self._accessory_quantities(self._unrecorded_accessory_rows),
            other_text=self._unrecorded_other_text.text(),
        )

    def _draft_items_preview(self) -> list[HandoverItemDraft]:
        items = list(self._selected_items)
        if self._mode == SUPPLY:
            items.extend(self._supply_accessory_drafts())
        elif self._mode == RETURN and self._unrecorded.isChecked():
            items.extend(self._unrecorded_accessory_drafts())
        return items

    def _reset_status_hint(self) -> None:
        self._status.setText(_STATUS_HINT)

    def _on_manual_type_changed(self, text: str) -> None:
        if text.strip():
            self._reset_status_hint()

    def _reload_outstanding(self) -> None:
        employee = self._employee
        self._outstanding = outstanding_assets(
            self._service.store,
            employee_object_id=employee.object_id,
            employee_upn=employee.upn or None,
            employee_display_name=employee.display_name or None,
        )
        self._outstanding_table.blockSignals(True)
        self._outstanding_table.setRowCount(len(self._outstanding))
        for row, asset in enumerate(self._outstanding):
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            )
            check.setCheckState(Qt.CheckState.Unchecked)
            self._outstanding_table.setItem(row, 0, check)
            label = asset.display_name
            if asset.quantity_remaining > 1:
                label = f"{asset.quantity_remaining} × {label}"
            self._outstanding_table.setItem(row, 1, QTableWidgetItem(label))
            self._outstanding_table.setItem(
                row, 2, QTableWidgetItem(asset.serial or asset.asset_identifier or "")
            )
            self._outstanding_table.setItem(
                row, 3, QTableWidgetItem(asset.supplied_at[:10])
            )
            self._outstanding_table.setItem(
                row, 4, QTableWidgetItem(str(asset.quantity_remaining))
            )
            qty = QSpinBox()
            qty.setObjectName(f"ReturnQty_{row}")
            qty.setRange(1, asset.quantity_remaining)
            qty.setValue(1)
            qty.setEnabled(False)
            self._outstanding_table.setCellWidget(row, 5, qty)
        self._outstanding_table.blockSignals(False)

    def _on_outstanding_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        spin = self._outstanding_table.cellWidget(item.row(), 5)
        if isinstance(spin, QSpinBox):
            spin.setEnabled(item.checkState() == Qt.CheckState.Checked)

    def _return_quantity_for_row(self, row: int, asset: OutstandingAsset) -> int:
        spin = self._outstanding_table.cellWidget(row, 5)
        if isinstance(spin, QSpinBox):
            return spin.value()
        return asset.quantity_remaining

    def _collect_return_selection(self) -> None:
        if self._mode != RETURN:
            return
        selected: list[HandoverItemDraft] = [
            item
            for item in self._selected_items
            if item.source_supply_item_id is None
        ]
        for row, asset in enumerate(self._outstanding):
            check = self._outstanding_table.item(row, 0)
            if check is None or check.checkState() != Qt.CheckState.Checked:
                continue
            quantity = self._return_quantity_for_row(row, asset)
            selected.append(
                HandoverItemDraft(
                    item_kind=asset.item_kind,
                    display_name=asset.display_name,
                    quantity=quantity,
                    serial=asset.serial,
                    manufacturer=asset.manufacturer,
                    model=asset.model,
                    asset_identifier=asset.asset_identifier,
                    intune_device_id=asset.intune_device_id,
                    source_supply_item_id=asset.supply_item_id,
                    source_supply_event_id=asset.supply_event_id,
                    metadata={"returned_from": asset.supply_item_id},
                )
            )
        self._selected_items = selected
        self._refresh_selected()

    def _toggle_unrecorded(self, checked: bool) -> None:
        self._unrecorded_box.setEnabled(checked)

    def _add_unrecorded_item(self) -> None:
        name = self._unrecorded_name.text().strip()
        if not name:
            return
        self.add_item(
            item_manual(
                asset_type=name,
                serial=self._unrecorded_serial.text().strip() or None,
                description=name,
            )
        )
        self._unrecorded.setChecked(True)

    def _apply_saved_it(self) -> None:
        if self._handover_dir is None:
            self._status.setText("No local signature store is configured.")
            return
        image = load_technician_signature(self._handover_dir)
        if image is None:
            self._status.setText("No saved IT signature was found.")
            return
        self._it_pad.load_image(image)

    def _save_and_generate(self) -> None:
        if self._mode == RETURN:
            self._collect_return_selection()
        try:
            draft = self.current_draft()
        except HandoverValidationError as error:
            QMessageBox.warning(self, "Asset Handover", str(error))
            return
        try:
            event = self._service.record(
                draft,
                user_signature=self._user_pad.to_image()
                if self._user_pad.has_mark()
                else None,
                it_signature=self._it_pad.to_image()
                if self._it_pad.has_mark()
                else None,
            )
        except AlreadyReturnedError as error:
            QMessageBox.warning(self, "Asset Handover", str(error))
            return
        except (HandoverValidationError, DocumentGenerationError) as error:
            QMessageBox.warning(self, "Asset Handover", str(error))
            return
        if self._save_it.isChecked() and self._handover_dir is not None:
            try:
                save_technician_signature(self._handover_dir, self._it_pad.to_image())
            except RuntimeError as error:
                self._status.setText(str(error))
        self._last_event = event
        self._user_pad.clear()
        self._selected_items.clear()
        self._refresh_selected()
        self._result.setText(
            f"Saved {event.event_type} record {event.event_id}\n"
            f"PDF: {event.generated_pdf_path}\n"
            f"SHA-256: {event.document_sha256}"
        )
        self._wizard.setCurrentIndex(PAGE_RESULT)
        self._next.setVisible(False)
        self._save.setVisible(False)
        self._status.setText("Record saved. This did not mutate Graph or Intune.")

    def _refresh_history(self) -> None:
        query = self._history_search.text()
        events = self._service.store.search_history(query)
        self._history_table.setRowCount(len(events))
        for row, event in enumerate(events):
            assets = ", ".join(
                item.serial or item.display_name for item in event.items[:4]
            )
            pdf = "PDF" if event.generated_pdf_path else "—"
            values = (
                event.created_at[:10],
                event.event_type,
                event.employee_display_name,
                assets,
                pdf,
            )
            for column, value in enumerate(values):
                self._history_table.setItem(row, column, QTableWidgetItem(value))
        summaries = outstanding_summaries(self._service.store)
        self._outstanding_view.setPlainText(
            "\n".join(summaries) if summaries else "No outstanding assets."
        )
