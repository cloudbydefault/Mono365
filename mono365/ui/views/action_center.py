"""Action staging, preview, and execution."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DELETE_USERS,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_OFFBOARD_USERS,
)
from mono365.actions.shared_mailbox_delegation import permission_label
from mono365.actions.shared_mailbox_delegation import ExchangePermissionKind
from mono365.actions.targets import ActionTargetOrigin
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.ui.action_result_details import (
    compact_result_table_detail,
    compact_result_table_step,
    default_result_row_index,
    format_result_details_body,
    result_details_summary,
    result_table_step_full_label,
)
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    retire_table_column_layout,
    uniform_data_columns,
)
from mono365.ui.widgets import EmptyStateView, ResultBanner

_SCOPE_MIN_HEIGHT = 120
_SCOPE_MAX_HEIGHT = 260
_RESULTS_MAX_VISIBLE_ROWS = 6
_PREVIEW_MAX_VISIBLE_ROWS = 12


class ActionCenterView(QWidget):
    new_action_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._empty = EmptyStateView(
            "Action Center",
            "Select an action from Home or Identity to stage targets, review a preview, "
            "and execute with explicit confirmation.",
        )
        self._panel = QWidget()
        panel_layout = QVBoxLayout(self._panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        # Keep the tables at usable row heights. If there isn't enough space,
        # scroll the content rather than shrinking both tables to their headers.
        # The action footer remains outside the scrolling area.
        self._content_scroll = QScrollArea()
        self._content_scroll.setObjectName("ActionCenterContentScroll")
        self._content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._content_scroll.setWidgetResizable(True)
        self._content_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(24, 22, 24, 12)
        content_layout.setSpacing(10)
        self._content_scroll.setWidget(content)
        panel_layout.addWidget(self._content_scroll, 1)
        self._summary = QLabel("No action staged")
        self._summary.setObjectName("PageTitle")
        self._meta = QLabel()
        self._meta.setObjectName("Muted")
        self._meta.setWordWrap(True)
        self._outcome_banner = ResultBanner("Ready to review", tone="info")
        self._outcome_banner.hide()
        self._scope_box = QGroupBox("Scope preview")
        scope_layout = QVBoxLayout(self._scope_box)
        scope_layout.setContentsMargins(12, 16, 12, 12)
        self._scope_preview = QPlainTextEdit()
        self._scope_preview.setReadOnly(True)
        self._scope_preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._scope_preview.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scope_preview.setMinimumHeight(_SCOPE_MIN_HEIGHT)
        self._scope_preview.setMaximumHeight(_SCOPE_MAX_HEIGHT)
        scope_policy = QSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        scope_policy.setVerticalStretch(0)
        self._scope_preview.setSizePolicy(scope_policy)
        scope_layout.addWidget(self._scope_preview)
        self._scope_box.hide()
        self._note = QLabel()
        self._note.setWordWrap(True)
        self._status = QLabel()
        self._status.setObjectName("Muted")
        self._completed_preview_operation_id: str | None = None
        self._original_targets_expanded = False
        self._original_targets_toggle = QPushButton()
        self._original_targets_toggle.setObjectName("OriginalTargetsToggle")
        self._original_targets_toggle.setFlat(True)
        self._original_targets_toggle.setStyleSheet("text-align: left;")
        self._original_targets_toggle.hide()
        self._original_targets_toggle.clicked.connect(self._toggle_original_targets)
        self._table = QTableWidget(0, 7)
        self._table.setHorizontalHeaderLabels(
            ("User", "UPN", "Live", "Current", "Planned", "Eligibility", "Warnings")
        )
        table_policy = QSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        table_policy.setVerticalStretch(1)
        self._table.setSizePolicy(table_policy)
        self._table.setMinimumHeight(_two_row_table_minimum_height(self._table))
        self._results = QTableWidget(0, 6)
        self._results.setHorizontalHeaderLabels(
            ("User", "UPN", "Outcome", "Verification", "Detail", "Request ID")
        )
        self._results_column_layout_schema: str | None = None
        self._plan_column_layout_schema: str | None = None
        self._configure_plan_table_column_layout(
            "user",
            device_plan=False,
            exchange_permission_plan=False,
        )
        self._sync_results_table_column_layout("user_6")
        self._table.verticalHeader().setVisible(False)
        self._results.verticalHeader().setVisible(False)
        results_policy = QSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        results_policy.setVerticalStretch(1)
        self._results.setSizePolicy(results_policy)
        self._results.setMinimumHeight(_two_row_table_minimum_height(self._results))
        self._results.hide()
        self._result_details_box = QGroupBox("Result details")
        details_layout = QVBoxLayout(self._result_details_box)
        details_layout.setContentsMargins(12, 16, 12, 12)
        self._details_layout = details_layout
        self._result_details_summary = QLabel()
        self._result_details_summary.setObjectName("ResultDetailsSummary")
        self._result_details_summary.setWordWrap(True)
        self._result_details_summary.hide()
        details_layout.addWidget(self._result_details_summary)
        self._result_details = QPlainTextEdit()
        self._result_details.setReadOnly(True)
        self._result_details.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._result_details.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._result_details.setMinimumHeight(72)
        self._result_details.setMaximumHeight(160)
        details_layout.addWidget(self._result_details)
        self._result_details_box.hide()
        self._execution_results: tuple[ActionTargetResult, ...] = ()
        self._results_action_id: str | None = None
        self._results_device_plan = False
        self._results_exchange_permission_plan = False
        self._results.itemSelectionChanged.connect(self._on_result_row_selected)
        self._resolve_unresolved = QPushButton("Resolve unresolved users…")
        self._resolve_unresolved.setEnabled(False)
        self._resolve_handler = None
        self._resolve_unresolved.clicked.connect(self._resolve_clicked)
        self._execute = QPushButton("Execute action")
        self._execute.setEnabled(False)
        self._execute.clicked.connect(self._execute_clicked)
        self._execute_handler = None
        self._new_action = QPushButton("New action")
        self._new_action.setObjectName("PrimaryAction")
        self._new_action.hide()
        self._new_action.clicked.connect(self.new_action_requested.emit)
        self._busy = False
        content_layout.addWidget(self._summary)
        content_layout.addWidget(self._meta)
        content_layout.addWidget(self._outcome_banner)
        content_layout.addWidget(self._scope_box)
        content_layout.addWidget(self._note)
        content_layout.addWidget(self._status)
        content_layout.addWidget(self._original_targets_toggle)
        content_layout.addWidget(self._table, 0)
        content_layout.addWidget(self._results, 0)
        content_layout.addWidget(self._result_details_box)
        self._content_layout = content_layout

        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(24, 0, 24, 24)
        footer_layout.setSpacing(10)
        footer_layout.addWidget(self._resolve_unresolved)
        action_row = QHBoxLayout()
        action_row.addStretch()
        action_row.addWidget(self._execute)
        action_row.addWidget(self._new_action)
        footer_layout.addLayout(action_row)
        panel_layout.addWidget(footer)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(self._empty)
        self._layout.addWidget(self._panel)
        self._panel.hide()

    def set_execute_handler(self, handler) -> None:
        self._execute_handler = handler

    def set_resolve_handler(self, handler) -> None:
        self._resolve_handler = handler

    def set_assisted_resolution_available(self, available: bool) -> None:
        self._resolve_unresolved.setEnabled(available and not self._busy)

    def _resolve_clicked(self) -> None:
        if self._resolve_handler is not None and not self._busy:
            self._resolve_handler()

    def set_busy(self, busy: bool, *, message: str | None = None) -> None:
        self._busy = busy
        if message:
            self._status.setText(message)
        elif not busy:
            self._status.clear()

    def _execute_clicked(self) -> None:
        if self._execute_handler is not None and not self._busy:
            self._execute_handler()

    def _set_scope_preview(self, text: str | None) -> None:
        cleaned = (text or "").strip()
        if cleaned:
            self._scope_preview.setPlainText(cleaned)
            self._scope_box.show()
        else:
            self._scope_preview.clear()
            self._scope_box.hide()

    def show_plan(
        self,
        plan: ActionPlan | None,
        preflight: ActionPreflight | None,
        *,
        execution: ActionExecutionResult | None = None,
        busy: bool = False,
        password_reset_summary: str | None = None,
        password_reset_ready: bool = True,
        tap_summary: str | None = None,
        tap_ready: bool = True,
        offboarding_summary: str | None = None,
        offboarding_ready: bool = True,
        group_copy_summary: str | None = None,
        group_copy_ready: bool = True,
        group_management_summary: str | None = None,
        group_management_ready: bool = True,
        access_package_management_summary: str | None = None,
        access_package_management_ready: bool = True,
        autopilot_deregistration_summary: str | None = None,
        autopilot_deregistration_ready: bool = True,
        intune_device_delete_summary: str | None = None,
        intune_device_delete_ready: bool = True,
        intune_device_delete_wipe: bool = False,
        shared_mailbox_delegation_summary: str | None = None,
        shared_mailbox_delegation_ready: bool = True,
        assisted_resolution_available: bool = False,
    ) -> None:
        self._busy = busy
        if plan is None:
            self._panel.hide()
            self._empty.show()
            self._results.hide()
            self._new_action.hide()
            self._outcome_banner.hide()
            return
        self._empty.hide()
        self._panel.show()
        operator = plan.operator.user_principal_name or plan.operator.display_name or plan.operator.object_id
        self._summary.setText(f"Action: {plan.action_label}")
        meta_lines = [
            f"Tenant: {plan.tenant_id}",
            f"Operator: {operator}",
            f"Targets: {len(plan.targets)} · Operation ID: {plan.operation_id}",
        ]
        self._meta.setText("\n".join(meta_lines))

        scope_parts: list[str] = []
        if password_reset_summary:
            scope_parts.append(password_reset_summary)
        if tap_summary:
            scope_parts.append(tap_summary)
        if offboarding_summary:
            scope_parts.append(offboarding_summary)
        if group_copy_summary:
            scope_parts.append(group_copy_summary)
        if group_management_summary:
            scope_parts.append(group_management_summary)
        if access_package_management_summary:
            scope_parts.append(access_package_management_summary)
        if autopilot_deregistration_summary:
            scope_parts.append(autopilot_deregistration_summary)
        if intune_device_delete_summary:
            scope_parts.append(intune_device_delete_summary)
        if shared_mailbox_delegation_summary:
            scope_parts.append(shared_mailbox_delegation_summary)
        self._set_scope_preview("\n\n".join(scope_parts) if scope_parts else None)

        device_plan = _is_device_plan(plan)
        exchange_permission_plan = _is_exchange_permission_plan(plan)
        self._configure_plan_table_column_layout(
            _action_center_plan_schema(
                device_plan=device_plan,
                exchange_permission_plan=exchange_permission_plan,
            ),
            device_plan=device_plan,
            exchange_permission_plan=exchange_permission_plan,
        )

        if plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            self._note.setText(
                "Access Package requests are processed asynchronously by Microsoft Entra. "
                "A successful request may remain in delivery for some time."
            )
        elif plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            self._note.setText(
                "This removes Windows Autopilot registrations only. "
                "Intune and Entra device records are not deleted."
            )
        elif plan.action_id == ACTION_DELETE_INTUNE_DEVICES:
            self._note.setText(
                "This deletes Intune managed-device records only. "
                "Microsoft Entra and Autopilot records are not deleted. "
                "Client Retire/Wipe completion is not verified."
            )
        elif plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            self._note.setText(
                "Changes apply in Exchange Online only. Full Access does not grant "
                "Send As; Send As does not grant mailbox access."
            )
        elif plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS:
            self._note.setText(
                "Changes apply in Exchange Online only. Full Access is not available "
                "for distribution lists."
            )
        elif plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
            self._note.setText(
                "Adds or removes users as members of Exchange distribution lists. "
                "Send As and Send on Behalf are not changed."
            )
        elif plan.action_id == "identity.revoke_sessions":
            self._note.setText(
                "Microsoft Graph session revocation may take several minutes to take effect."
            )
        elif preflight and preflight.blocked_reason:
            self._note.setText(f"Blocked: {preflight.blocked_reason}")
        else:
            self._note.setText("")
        self._table.setRowCount(len(plan.targets))
        for row, item in enumerate(plan.targets):
            target = item.target
            name = target.display_name or target.input_token or "—"
            if exchange_permission_plan:
                permission_key = target.exchange_permission_kind or ""
                try:
                    permission_name = permission_label(
                        ExchangePermissionKind(permission_key)
                    )
                except ValueError:
                    permission_name = permission_key or "—"
                secondary = target.exchange_delegate_display_name or (
                    target.user_principal_name or "—"
                )
                values = (
                    name,
                    secondary,
                    permission_name,
                    item.current_state,
                    item.planned_change,
                    item.eligibility.value,
                    item.block_reason or "—",
                )
            else:
                secondary = (
                    target.serial_number or "—"
                    if device_plan
                    else (target.user_principal_name or "—")
                )
                live_state = item.live_state
                if target.origin is ActionTargetOrigin.ASSISTED_LIVE:
                    live_state = f"{live_state} · assisted"
                warning_parts = list(item.warnings)
                if target.origin is ActionTargetOrigin.ASSISTED_LIVE and target.input_token:
                    warning_parts.append(f"Original input: {target.input_token}")
                warning_text = " · ".join(warning_parts) if warning_parts else (
                    item.block_reason or "—"
                )
                values = (
                    name,
                    secondary,
                    live_state,
                    item.current_state,
                    item.planned_change,
                    item.eligibility.value,
                    warning_text,
                )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if device_plan and target.object_id:
                    cell.setToolTip(_device_id_tooltip(plan.action_id, target.object_id))
                self._table.setItem(row, column, cell)

        if execution is not None:
            self._populate_results(
                execution.target_results,
                show_step_column=plan.action_id
                in {
                    ACTION_OFFBOARD_USERS,
                    ACTION_DELETE_USERS,
                    ACTION_COPY_GROUP_MEMBERSHIPS,
                    ACTION_MANAGE_GROUP_MEMBERSHIPS,
                    ACTION_MANAGE_ACCESS_PACKAGES,
                    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
                    ACTION_DELETE_INTUNE_DEVICES,
                    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
                    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
                    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
                },
                device_plan=device_plan,
                exchange_permission_plan=exchange_permission_plan,
                action_id=plan.action_id,
            )
            self._results.show()
            self._result_details_box.show()
        else:
            self._results.setRowCount(0)
            self._results.hide()
            self._result_details_box.hide()
            self._execution_results = ()
            self._results_action_id = None
            self._results_device_plan = False
            self._results_exchange_permission_plan = False

        if exchange_permission_plan:
            self._resolve_unresolved.hide()
            self.set_assisted_resolution_available(False)
        else:
            self._resolve_unresolved.show()
            self.set_assisted_resolution_available(
                assisted_resolution_available and not device_plan
            )
        executing = busy or plan.status is ActionStatus.EXECUTING
        if executing:
            if plan.status is ActionStatus.EXECUTING:
                self._status.setText(_execute_busy_label(plan.action_id))
            elif busy and not self._status.text():
                self._status.setText("Preparing preview… resolving live targets.")
        else:
            self._status.clear()
        finished = plan.status in {
            ActionStatus.SUCCEEDED,
            ActionStatus.PARTIAL,
            ActionStatus.UNCERTAIN,
            ActionStatus.FAILED,
        }
        self._execute.setEnabled(
            plan.ready_to_confirm
            and password_reset_ready
            and tap_ready
            and offboarding_ready
            and group_copy_ready
            and group_management_ready
            and access_package_management_ready
            and autopilot_deregistration_ready
            and intune_device_delete_ready
            and shared_mailbox_delegation_ready
            and not executing
            and not finished
        )
        if device_plan:
            self._execute.setObjectName("DestructiveAction")
        else:
            self._execute.setObjectName("")
        self._execute.style().unpolish(self._execute)
        self._execute.style().polish(self._execute)
        if executing:
            self._execute.setText(_execute_busy_label(plan.action_id))
            self._execute.setEnabled(False)
            self._outcome_banner.hide()
            self._new_action.hide()
        elif finished:
            self._execute.setText(f"Finished · {plan.status.value}")
            self._execute.setEnabled(False)
            self._show_outcome_banner(plan.status)
            self._new_action.show()
        else:
            self._new_action.hide()
            self._outcome_banner.hide()
            self._execute.setText(
                _execute_idle_label(
                    plan.action_id,
                    wipe=intune_device_delete_wipe,
                )
            )

        self._apply_target_preview_layout(
            plan,
            execution=execution,
            finished=finished,
            executing=executing,
        )
        self._content_scroll.verticalScrollBar().setValue(0)

    def _toggle_original_targets(self) -> None:
        self._original_targets_expanded = not self._original_targets_expanded
        target_count = self._table.rowCount()
        self._original_targets_toggle.setText(
            _original_targets_heading(target_count, self._original_targets_expanded)
        )
        if self._original_targets_expanded:
            self._table.show()
            _apply_preview_table_height(self._table, target_count)
        else:
            self._table.hide()
        self._content_layout.setStretchFactor(self._table, 0)
        self._content_layout.setStretchFactor(self._results, 0)

    def _apply_target_preview_layout(
        self,
        plan: ActionPlan,
        *,
        execution: ActionExecutionResult | None,
        finished: bool,
        executing: bool,
    ) -> None:
        target_count = len(plan.targets)
        completed_with_results = execution is not None and finished and not executing

        if completed_with_results:
            if plan.operation_id != self._completed_preview_operation_id:
                self._completed_preview_operation_id = plan.operation_id
                self._original_targets_expanded = False
            self._original_targets_toggle.setText(
                _original_targets_heading(
                    target_count,
                    self._original_targets_expanded,
                )
            )
            self._original_targets_toggle.show()
            if self._original_targets_expanded:
                self._table.show()
                _apply_preview_table_height(self._table, target_count)
            else:
                self._table.hide()
            result_count = len(execution.target_results)
            _apply_results_table_height(
                self._results,
                result_count,
                completed=True,
            )
            self._result_details.setMinimumHeight(36)
            self._result_details.setMaximumHeight(40)
            self._details_layout.setContentsMargins(8, 12, 8, 8)
            self._content_layout.setSpacing(6)
            self._content_layout.setContentsMargins(24, 14, 24, 8)
            if not self._note.text().strip():
                self._note.hide()
            else:
                self._note.show()
            if not self._status.text().strip():
                self._status.hide()
            else:
                self._status.show()
        else:
            if execution is None:
                self._completed_preview_operation_id = None
                self._original_targets_expanded = False
            self._original_targets_toggle.hide()
            self._table.show()
            _apply_preview_table_height(self._table, target_count)
            self._note.show()
            self._status.show()
            self._result_details.setMinimumHeight(72)
            self._result_details.setMaximumHeight(160)
            self._details_layout.setContentsMargins(12, 16, 12, 12)
            self._content_layout.setSpacing(10)
            self._content_layout.setContentsMargins(24, 22, 24, 12)
            if execution is not None:
                _apply_results_table_height(
                    self._results,
                    len(execution.target_results),
                    completed=False,
                )
            else:
                self._results.setMinimumHeight(
                    _two_row_table_minimum_height(self._results)
                )
                self._results.setMaximumHeight(16777215)
                self._results.setVerticalScrollBarPolicy(
                    Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                )

        for table in (self._table, self._results):
            policy = table.sizePolicy()
            policy.setVerticalStretch(0)
            table.setSizePolicy(policy)
        self._content_layout.setStretchFactor(self._table, 0)
        self._content_layout.setStretchFactor(self._results, 0)

    def _populate_results(
        self,
        results: tuple[ActionTargetResult, ...],
        *,
        show_step_column: bool = False,
        device_plan: bool = False,
        exchange_permission_plan: bool = False,
        action_id: str | None = None,
    ) -> None:
        self._execution_results = results
        self._results_action_id = action_id
        self._results_device_plan = device_plan
        self._results_exchange_permission_plan = exchange_permission_plan
        results_schema = _action_center_results_schema(
            exchange_permission_plan=exchange_permission_plan,
            device_plan=device_plan,
            show_step_column=show_step_column,
        )
        self._sync_results_table_column_layout(results_schema)
        self._results.setRowCount(len(results))
        for row, result in enumerate(results):
            target = result.target
            name = target.display_name or target.input_token or "—"
            full_detail = result.safe_error or "—"
            detail = compact_result_table_detail(result)
            full_step_label = result_table_step_full_label(result)
            step = compact_result_table_step(result)
            if exchange_permission_plan:
                permission_key = target.exchange_permission_kind or ""
                try:
                    permission_name = permission_label(
                        ExchangePermissionKind(permission_key)
                    )
                except ValueError:
                    permission_name = permission_key or "—"
                values = (
                    name,
                    target.exchange_delegate_display_name
                    or target.user_principal_name
                    or "—",
                    permission_name,
                    result.outcome.value,
                    _verification_label(result),
                    detail,
                    result.request_id or "—",
                )
            else:
                secondary = (
                    target.serial_number or "—"
                    if device_plan
                    else (target.user_principal_name or "—")
                )
                if device_plan or show_step_column:
                    values = (
                        name,
                        secondary,
                        step,
                        result.outcome.value,
                        _verification_label(result),
                        detail,
                        result.request_id or "—",
                    )
                else:
                    values = (
                        name,
                        secondary,
                        result.outcome.value,
                        _verification_label(result),
                        detail,
                        result.request_id or "—",
                    )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if device_plan and target.object_id:
                    cell.setToolTip(_device_id_tooltip(action_id, target.object_id))
                detail_column = 5 if len(values) >= 7 else 4
                if column == detail_column and full_detail not in {"—", detail}:
                    cell.setToolTip(full_detail)
                if (
                    (device_plan or show_step_column)
                    and column == 2
                    and full_step_label
                    and full_step_label != step
                ):
                    cell.setToolTip(full_step_label)
                self._results.setItem(row, column, cell)
        self._select_default_result_row()

    def _select_default_result_row(self) -> None:
        index = default_result_row_index(self._execution_results)
        if index < 0:
            self._result_details.clear()
            self._result_details_summary.clear()
            self._result_details_summary.hide()
            return
        self._results.blockSignals(True)
        try:
            self._results.selectRow(index)
        finally:
            self._results.blockSignals(False)
        self._show_result_details(index)

    def _on_result_row_selected(self) -> None:
        selected = self._results.selectedItems()
        if not selected:
            return
        self._show_result_details(selected[0].row())

    def _show_result_details(self, row: int) -> None:
        if row < 0 or row >= len(self._execution_results):
            self._result_details.clear()
            self._result_details_summary.clear()
            self._result_details_summary.hide()
            return
        result = self._execution_results[row]
        summary = result_details_summary(
            result,
            action_id=self._results_action_id,
        )
        if summary:
            self._result_details_summary.setText(summary)
            self._result_details_summary.show()
        else:
            self._result_details_summary.clear()
            self._result_details_summary.hide()
        self._result_details.setPlainText(
            format_result_details_body(
                result,
                action_id=self._results_action_id,
                device_plan=self._results_device_plan,
                exchange_permission_plan=self._results_exchange_permission_plan,
            )
        )

    def _configure_plan_table_column_layout(
        self,
        schema: str,
        *,
        device_plan: bool,
        exchange_permission_plan: bool,
    ) -> None:
        if schema == self._plan_column_layout_schema:
            return
        retire_table_column_layout(self._table, flush=True)
        if device_plan:
            labels = (
                "Device",
                "Serial",
                "Live",
                "Current",
                "Planned",
                "Eligibility",
                "Warnings",
            )
        elif exchange_permission_plan:
            labels = (
                "Shared mailbox",
                "Delegate",
                "Permission",
                "Current",
                "Planned",
                "Eligibility",
                "Warnings",
            )
        else:
            labels = (
                "User",
                "UPN",
                "Live",
                "Current",
                "Planned",
                "Eligibility",
                "Warnings",
            )
        self._table.setHorizontalHeaderLabels(labels)
        attach_table_column_layout(
            self._table,
            settings_key=f"views.action_center.plan.{schema}",
            columns=uniform_data_columns(7, default_width=120),
            schema_id=schema,
        )
        self._plan_column_layout_schema = schema

    def _sync_results_table_column_layout(self, schema: str) -> None:
        if schema == self._results_column_layout_schema:
            return
        retire_table_column_layout(self._results, flush=True)
        labels = _action_center_results_header_labels(schema)
        self._results.setColumnCount(len(labels))
        self._results.setHorizontalHeaderLabels(labels)
        attach_table_column_layout(
            self._results,
            settings_key=f"views.action_center.results.{schema}",
            columns=_action_center_results_column_specs(schema),
            schema_id=schema,
        )
        self._results_column_layout_schema = schema

    def _show_outcome_banner(self, status: ActionStatus) -> None:
        messages = {
            ActionStatus.SUCCEEDED: (
                "Succeeded",
                "Verified results are listed below. Start a new action when you are ready.",
                "ok",
            ),
            ActionStatus.PARTIAL: (
                "Partial",
                "Some targets completed. Review failed or skipped rows before continuing.",
                "warn",
            ),
            ActionStatus.UNCERTAIN: (
                "Uncertain",
                "Microsoft did not confirm success. Do not treat this operation as completed.",
                "warn",
            ),
            ActionStatus.FAILED: (
                "Failed",
                "The operation did not complete. Review details before retrying.",
                "bad",
            ),
        }
        title, detail, tone = messages.get(
            status, ("Finished", status.value, "info")
        )
        self._outcome_banner.set_message(title, detail, tone=tone)
        self._outcome_banner.show()


def _original_targets_heading(target_count: int, expanded: bool) -> str:
    action = "Hide details" if expanded else "Show details"
    return f"Original targets ({target_count}) — {action}"


def _table_height_for_visible_rows(table: QTableWidget, visible_rows: int) -> int:
    if visible_rows <= 0:
        return 0
    return (
        table.horizontalHeader().sizeHint().height()
        + visible_rows * table.verticalHeader().defaultSectionSize()
        + table.horizontalScrollBar().sizeHint().height()
        + 2 * table.frameWidth()
        + 8
    )


def _two_row_table_minimum_height(table: QTableWidget) -> int:
    """Reserve room for headers, two data rows, and horizontal scrolling."""

    return _table_height_for_visible_rows(table, 2)


def _apply_preview_table_height(table: QTableWidget, row_count: int) -> None:
    if row_count <= 0:
        table.setMinimumHeight(_two_row_table_minimum_height(table))
        table.setMaximumHeight(16777215)
        return
    min_visible = min(2, row_count)
    max_visible = min(row_count, _PREVIEW_MAX_VISIBLE_ROWS)
    table.setMinimumHeight(_table_height_for_visible_rows(table, min_visible))
    table.setMaximumHeight(_table_height_for_visible_rows(table, max_visible))
    if row_count > max_visible:
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    else:
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


def _apply_results_table_height(
    table: QTableWidget,
    row_count: int,
    *,
    completed: bool,
) -> None:
    if row_count <= 0:
        return
    min_visible = min(2, row_count)
    max_visible = min(row_count, _RESULTS_MAX_VISIBLE_ROWS)
    if completed and row_count <= _RESULTS_MAX_VISIBLE_ROWS:
        max_visible = row_count
    min_height = _table_height_for_visible_rows(table, min_visible)
    max_height = _table_height_for_visible_rows(table, max_visible)
    table.setMinimumHeight(min_height)
    table.setMaximumHeight(max_height)
    if row_count > max_visible:
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    else:
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


def _action_center_plan_schema(
    *,
    device_plan: bool,
    exchange_permission_plan: bool,
) -> str:
    if exchange_permission_plan:
        return "exchange"
    if device_plan:
        return "device"
    return "user"


def _action_center_results_schema(
    *,
    exchange_permission_plan: bool,
    device_plan: bool,
    show_step_column: bool,
) -> str:
    if exchange_permission_plan:
        return "exchange"
    if device_plan:
        return "device"
    if show_step_column:
        return "user_7"
    return "user_6"


def _action_center_results_header_labels(schema: str) -> tuple[str, ...]:
    if schema == "exchange":
        return (
            "Shared mailbox",
            "Delegate",
            "Permission",
            "Outcome",
            "Verification",
            "Detail",
            "Request ID",
        )
    if schema == "device":
        return (
            "Device",
            "Serial",
            "Step",
            "Outcome",
            "Verification",
            "Detail",
            "Request ID",
        )
    if schema == "user_7":
        return (
            "User",
            "UPN",
            "Step",
            "Outcome",
            "Verification",
            "Detail",
            "Request ID",
        )
    if schema == "user_6":
        return (
            "User",
            "UPN",
            "Outcome",
            "Verification",
            "Detail",
            "Request ID",
        )
    raise ValueError(f"Unexpected Action Center results schema: {schema!r}")


def _action_center_results_column_specs(
    schema: str,
) -> tuple[TableColumnSpec, ...]:
    fit = TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88)
    data = TableColumnSpec(default_width=128)
    if schema == "user_6":
        return (data, data, fit, fit, fit, data)
    if schema in {"user_7", "device", "exchange"}:
        return (data, data, data, fit, fit, fit, data)
    raise ValueError(f"Unexpected Action Center results schema: {schema!r}")


def _is_exchange_permission_plan(plan: ActionPlan) -> bool:
    if plan.targets:
        return plan.targets[0].target.target_type == "exchange_permission"
    return plan.action_id in {
        ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    }


def _is_device_plan(plan: ActionPlan) -> bool:
    if plan.targets:
        return plan.targets[0].target.target_type == "device"
    return plan.action_id in {
        ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        ACTION_DELETE_INTUNE_DEVICES,
    }


def _device_id_tooltip(action_id: str | None, object_id: str) -> str:
    if action_id == ACTION_DELETE_INTUNE_DEVICES:
        return f"Managed device ID: {object_id}"
    return f"Autopilot object ID: {object_id}"


def _execute_idle_label(action_id: str, *, wipe: bool) -> str:
    if action_id == ACTION_DELETE_INTUNE_DEVICES:
        if wipe:
            return "Delete Intune device · WIPE"
        return "Delete Intune devices"
    if action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
        return "Deregister Autopilot devices"
    if action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
        return "Apply membership changes"
    return "Execute action"


def _execute_busy_label(action_id: str) -> str:
    if action_id == ACTION_DELETE_INTUNE_DEVICES:
        return "Deleting from Intune…"
    if action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
        return "Deregistering…"
    if action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
        return "Applying membership changes…"
    return "Executing…"


def _verification_label(result: ActionTargetResult) -> str:
    if result.outcome is TargetOutcome.SKIPPED:
        return "Skipped"
    if result.outcome is TargetOutcome.NO_CHANGE:
        label = result.requested_change or result.step_label
        if label == "Already a member":
            return "Already a member"
        if label == "Already not a member":
            return "Already not a member"
        return "Already disabled / no change"
    if result.verification is VerificationState.VERIFIED_SUCCESS:
        return "OK · Verified success"
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "Pending · Accepted — delayed effect"
    if result.verification is VerificationState.VERIFICATION_FAILED:
        return "Failed · Verification failed"
    if result.verification is VerificationState.UNCERTAIN:
        return "Uncertain · not confirmed"
    if result.outcome is TargetOutcome.FAILED:
        return "Failed"
    if result.outcome is TargetOutcome.BLOCKED:
        return "Blocked"
    return result.verification.value
