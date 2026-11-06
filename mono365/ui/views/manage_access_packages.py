"""Manage Access Packages — Users → Access Packages workflow (read-only)."""

from __future__ import annotations

from PyQt6.QtCore import QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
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

from mono365.actions.access_package_management import validate_mutual_exclusion
from mono365.actions.access_package_policy import AccessPackagePolicyKind
from mono365.targets.models import TargetIdentity
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.ui.access_package_management_state import (
    LIVE_ACCESS_PACKAGE_SEARCH_DEBOUNCE_MS,
    AccessPackageAssignSearchRow,
    AccessPackageInventoryPayload,
    AccessPackageManagementController,
    AccessPackageRemoveUnionRow,
    AccessPackageSearchMode,
    AccessPackageSearchPayload,
    assign_rows_from_catalog,
    delivered_counts_by_package,
    user_set_signature,
)
from mono365.ui.bulk_user_selector import BulkUserSelectorWidget
from mono365.ui.theme import COLORS
from mono365.ui.upn_resolver_state import UpnResolverController
from mono365.ui.review_prepare_ui import ReviewPrepareUI
from mono365.ui.widgets import (
    ResultBanner,
    ReviewPrepareIndicator,
    SelectionChip,
    WorkPanel,
    WorkflowStepper,
)
from mono365.ui.workflow_lifecycle import WorkflowOperationScope, WorkflowPhase

_PACKAGE_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_POLICY_ID_ROLE = Qt.ItemDataRole.UserRole + 2
_KIND_ROLE = Qt.ItemDataRole.UserRole + 3
_TABLE_MIN_HEIGHT = 330
_EMPTY_ASSIGN_STATUS = "Type to search access packages."

_POLICY_TOOLTIPS = {
    AccessPackagePolicyKind.REQUEST_POLICY: (
        "This policy requires a request workflow."
    ),
    AccessPackagePolicyKind.APPROVAL_REQUIRED: (
        "This policy requires approval."
    ),
    AccessPackagePolicyKind.AUTOMATIC: (
        "Automatic assignment policies cannot be assigned manually in v0.16."
    ),
    AccessPackagePolicyKind.UNSUPPORTED: (
        "Mono365 could not safely classify this policy."
    ),
}

WORKFLOW_PAGE_USERS = 0
WORKFLOW_PAGE_PACKAGES = 1


def _format_user_summary(identities: tuple[TargetIdentity, ...]) -> str:
    names = [identity.display_label for identity in identities]
    if not names:
        return ""
    if len(names) <= 3:
        return " · ".join(names)
    extra = len(names) - 3
    return f"{names[0]} · {names[1]} · {names[2]} · +{extra} more"


def _assign_key(package_id: str, policy_id: str) -> tuple[str, str]:
    return (package_id, policy_id)


def _assign_status_text(row: AccessPackageAssignSearchRow) -> str:
    if row.selected_user_count <= 0:
        return ""
    if row.assigned_user_count >= row.selected_user_count:
        return "Already assigned to all selected users"
    if row.assigned_user_count:
        return (
            f"Assigned to {row.assigned_user_count} / {row.selected_user_count} "
            "selected users"
        )
    return ""


class _AssignPackagesPanel(WorkPanel):
    selection_changed = pyqtSignal()
    live_search_requested = pyqtSignal(str)
    live_search_cleared = pyqtSignal()
    show_unavailable_toggled = pyqtSignal(bool)

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(
            "Assign packages",
            accent=COLORS["teal"],
            icon_name="plus",
            parent=parent,
        )
        self._selected: set[tuple[str, str]] = set()
        self._selected_order: list[tuple[str, str]] = []
        self._blocked_packages: set[str] = set()
        self._populating = False
        self._show_unavailable = False
        self._visible_rows: tuple[AccessPackageAssignSearchRow, ...] = ()

        self._query = QLineEdit()
        self._query.setPlaceholderText("Search access packages…")
        self._show_all = QPushButton("Show all")
        self._show_unavailable = QCheckBox("Show unavailable policies")
        self._show_unavailable.toggled.connect(self.show_unavailable_toggled.emit)
        self._status = QLabel(_EMPTY_ASSIGN_STATUS)
        self._status.setWordWrap(True)
        self._status.setObjectName("Muted")
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.timeout.connect(self._on_debounce_timeout)
        self._query.textEdited.connect(self._on_query_edited)
        self._query.returnPressed.connect(self._flush_live_search)

        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ["Select", "Access Package", "Policy", "Policy type", "Expiration"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        attach_table_column_layout(
            self._table,
            settings_key="views.manage_access_packages.assign",
            columns=(
                checkbox_column(),
                TableColumnSpec(default_width=180),
                TableColumnSpec(default_width=160),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
            ),
        )
        self._table.setMinimumHeight(_TABLE_MIN_HEIGHT)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        search_row = QHBoxLayout()
        search_row.addWidget(self._query, 1)
        search_row.addWidget(self._show_all)
        layout = self.body()
        layout.addLayout(search_row)
        layout.addWidget(self._show_unavailable)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)

    @property
    def show_all_button(self) -> QPushButton:
        return self._show_all

    @property
    def query(self) -> str:
        return self._query.text()

    @property
    def show_unavailable_policies(self) -> bool:
        return self._show_unavailable.isChecked()

    @property
    def selected_assign_keys(self) -> tuple[tuple[str, str], ...]:
        return tuple(self._selected_order)

    @property
    def selected_package_ids(self) -> frozenset[str]:
        return frozenset(key[0] for key in self._selected_order)

    def selected_assign_keys_ordered(self) -> tuple[tuple[str, str], ...]:
        return tuple(self._selected_order)

    def set_search_enabled(self, enabled: bool) -> None:
        self._show_all.setEnabled(enabled)
        self._query.setEnabled(enabled)
        if not enabled:
            self.stop_live_search_timer()

    def stop_live_search_timer(self) -> None:
        self._debounce.stop()

    def flush_pending_live_search(self) -> None:
        self._debounce.stop()
        self._on_debounce_timeout()

    def clear_query_without_live_search(self) -> None:
        self.stop_live_search_timer()
        with QSignalBlocker(self._query):
            self._query.clear()

    def set_searching_status(self, query: str) -> None:
        self._status.setText(f'Searching for "{query}"…')

    def set_loading_all(self) -> None:
        self._status.setText("Loading all access packages…")

    def set_blocked_package_ids(self, blocked: frozenset[str]) -> None:
        self._blocked_packages = {value.casefold() for value in blocked}
        self._refresh_checks()

    def clear_visible_results(self) -> None:
        self._table.setRowCount(0)
        self._visible_rows = ()
        self._status.setText(_EMPTY_ASSIGN_STATUS)

    def clear_selections(self) -> None:
        self._selected.clear()
        self._selected_order.clear()
        self._refresh_checks()

    def populate_rows(self, rows: tuple[AccessPackageAssignSearchRow, ...], *, complete: bool) -> None:
        self._visible_rows = rows
        self._populating = True
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            key = _assign_key(row.access_package_id, row.policy_id)
            if row.selectable:
                check = QTableWidgetItem("")
                check.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsSelectable
                )
                checked = key in self._selected
                if row.access_package_id.casefold() in self._blocked_packages:
                    check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    checked = False
                check.setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
                self._table.setItem(row_index, 0, check)
            else:
                placeholder = QTableWidgetItem("—")
                placeholder.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
                tooltip = _POLICY_TOOLTIPS.get(row.policy_kind, "")
                if tooltip:
                    placeholder.setToolTip(tooltip)
                self._table.setItem(row_index, 0, placeholder)
            package_label = row.package_display_name
            if row.is_hidden:
                package_label = f"{package_label} · Hidden"
            status = _assign_status_text(row)
            package_item = QTableWidgetItem(package_label)
            package_item.setData(_PACKAGE_ID_ROLE, row.access_package_id)
            package_item.setData(_POLICY_ID_ROLE, row.policy_id)
            package_item.setData(_KIND_ROLE, row.policy_kind)
            if status:
                package_item.setToolTip(status)
            if row.is_hidden:
                package_item.setToolTip(
                    (package_item.toolTip() + "\n" if package_item.toolTip() else "")
                    + "This access package is marked hidden in Entitlement Management."
                )
            self._table.setItem(row_index, 1, package_item)
            self._table.setItem(row_index, 2, QTableWidgetItem(row.policy_display_name))
            self._table.setItem(row_index, 3, QTableWidgetItem(row.policy_type_label))
            expiration = row.expiration_summary or "—"
            self._table.setItem(row_index, 4, QTableWidgetItem(expiration))
        self._populating = False
        if not rows:
            self._status.setText("No access packages found.")
            return
        suffix = "" if complete else " · Results may be incomplete."
        self._status.setText(f"{len(rows)} policies returned.{suffix}")

    def _on_query_edited(self, _text: str) -> None:
        needle = self._query.text().strip()
        if not needle:
            self.stop_live_search_timer()
            self.live_search_cleared.emit()
            return
        self._debounce.start(LIVE_ACCESS_PACKAGE_SEARCH_DEBOUNCE_MS)

    def _on_debounce_timeout(self) -> None:
        needle = self._query.text().strip()
        if needle:
            self.live_search_requested.emit(needle)

    def _flush_live_search(self) -> None:
        needle = self._query.text().strip()
        if not needle:
            self.stop_live_search_timer()
            self.live_search_cleared.emit()
            return
        self._debounce.stop()
        self.live_search_requested.emit(needle)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        package_item = self._table.item(item.row(), 1)
        if package_item is None:
            return
        package_id = package_item.data(_PACKAGE_ID_ROLE)
        policy_id = package_item.data(_POLICY_ID_ROLE)
        if not isinstance(package_id, str) or not isinstance(policy_id, str):
            return
        key = _assign_key(package_id, policy_id)
        if item.checkState() is Qt.CheckState.Checked:
            if package_id.casefold() in self._blocked_packages:
                self._populating = True
                item.setCheckState(Qt.CheckState.Unchecked)
                self._populating = False
                return
            if key not in self._selected:
                self._selected_order.append(key)
            self._selected.add(key)
        else:
            self._selected.discard(key)
            try:
                self._selected_order.remove(key)
            except ValueError:
                pass
        self.selection_changed.emit()

    def _refresh_checks(self) -> None:
        self._populating = True
        for row in range(self._table.rowCount()):
            check = self._table.item(row, 0)
            package_item = self._table.item(row, 1)
            if check is None or package_item is None:
                continue
            package_id = package_item.data(_PACKAGE_ID_ROLE)
            if not isinstance(package_id, str):
                continue
            key = _assign_key(
                package_id,
                package_item.data(_POLICY_ID_ROLE) or "",
            )
            if package_id.casefold() in self._blocked_packages:
                if check.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    check.setCheckState(Qt.CheckState.Unchecked)
                self._selected.discard(key)
                try:
                    self._selected_order.remove(key)
                except ValueError:
                    pass
        self._populating = False


class _RemovePackagesPanel(WorkPanel):
    selection_changed = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(
            "Remove packages",
            accent=COLORS["accent_secondary"],
            icon_name="minus",
            parent=parent,
        )
        self._selected: set[str] = set()
        self._selected_order: list[str] = []
        self._blocked: set[str] = set()
        self._populating = False
        self._all_rows: tuple[AccessPackageRemoveUnionRow, ...] = ()
        self._filter = ""

        self._query = QLineEdit()
        self._query.setPlaceholderText("Search current assignments…")
        self._query.textChanged.connect(self._on_filter_changed)
        self._status = QLabel("Loading current assignments…")
        self._status.setWordWrap(True)
        self._status.setObjectName("Muted")

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(
            ["Select", "Access Package", "Assigned users", "Policy"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        attach_table_column_layout(
            self._table,
            settings_key="views.manage_access_packages.current",
            columns=(
                checkbox_column(),
                TableColumnSpec(default_width=180),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=120),
                TableColumnSpec(default_width=160),
            ),
        )
        self._table.setMinimumHeight(_TABLE_MIN_HEIGHT)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        layout = self.body()
        layout.addWidget(self._query)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)

    @property
    def selected_package_ids(self) -> tuple[str, ...]:
        return tuple(self._selected_order)

    def set_inventory_enabled(self, enabled: bool) -> None:
        self._query.setEnabled(enabled)
        self._table.setEnabled(enabled)

    def set_inventory_status(self, text: str) -> None:
        self._status.setText(text)

    def set_progress(self, completed: int, total: int) -> None:
        self._status.setText(f"Loading current assignments… {completed} / {total}")

    def clear_inventory(self) -> None:
        self._all_rows = ()
        self._selected.clear()
        self._selected_order.clear()
        self._table.setRowCount(0)
        self._status.setText("Loading current assignments…")

    def clear_selections(self) -> None:
        self._selected.clear()
        self._selected_order.clear()
        self._refresh_visible_rows()

    def set_blocked_package_ids(self, blocked: frozenset[str]) -> None:
        self._blocked = {value.casefold() for value in blocked}
        self._refresh_visible_rows()

    def set_union_rows(
        self,
        rows: tuple[AccessPackageRemoveUnionRow, ...],
        *,
        complete: bool,
        error: str | None,
    ) -> None:
        self._all_rows = rows
        if error:
            self._status.setText(error)
        elif complete:
            self._status.setText(f"{len(rows)} packages with delivered assignments.")
        else:
            self._status.setText(
                "Current Access Package assignments could not be read completely."
            )
        self._refresh_visible_rows()

    def _on_filter_changed(self, text: str) -> None:
        self._filter = text.strip().casefold()
        self._refresh_visible_rows()

    def _filtered_rows(self) -> tuple[AccessPackageRemoveUnionRow, ...]:
        if not self._filter:
            return self._all_rows
        filtered: list[AccessPackageRemoveUnionRow] = []
        for row in self._all_rows:
            haystack = (
                f"{row.display_name} {row.policy_summary} {row.policy_tooltip}"
            ).casefold()
            if self._filter in haystack:
                filtered.append(row)
        return tuple(filtered)

    def _refresh_visible_rows(self) -> None:
        rows = self._filtered_rows()
        self._populating = True
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            selectable = (
                not row.ambiguous
                and row.assigned_user_count > 0
                and row.access_package_id.casefold() not in self._blocked
            )
            if selectable:
                check = QTableWidgetItem("")
                check.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsSelectable
                )
                checked = row.access_package_id in self._selected
                check.setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
                self._table.setItem(row_index, 0, check)
            else:
                placeholder = QTableWidgetItem("—")
                placeholder.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if row.ambiguous:
                    placeholder.setToolTip(row.policy_tooltip)
                self._table.setItem(row_index, 0, placeholder)
            name_item = QTableWidgetItem(row.display_name)
            name_item.setData(_PACKAGE_ID_ROLE, row.access_package_id)
            self._table.setItem(row_index, 1, name_item)
            users_item = QTableWidgetItem(
                f"{row.assigned_user_count} / {row.selected_user_count}"
            )
            self._table.setItem(row_index, 2, users_item)
            policy_item = QTableWidgetItem(row.policy_summary)
            if row.policy_tooltip:
                policy_item.setToolTip(row.policy_tooltip)
            self._table.setItem(row_index, 3, policy_item)
        self._populating = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        name_item = self._table.item(item.row(), 1)
        if name_item is None:
            return
        package_id = name_item.data(_PACKAGE_ID_ROLE)
        if not isinstance(package_id, str):
            return
        key = package_id.casefold()
        if item.checkState() is Qt.CheckState.Checked:
            if key in self._blocked:
                self._populating = True
                item.setCheckState(Qt.CheckState.Unchecked)
                self._populating = False
                return
            if package_id not in self._selected:
                self._selected_order.append(package_id)
            self._selected.add(package_id)
        else:
            self._selected.discard(package_id)
            try:
                self._selected_order.remove(package_id)
            except ValueError:
                pass
        self.selection_changed.emit()


class ManageAccessPackagesView(QWidget):
    back_requested = pyqtSignal()
    review_prepare_requested = pyqtSignal(object, object, object)
    user_selection_changed = pyqtSignal()
    package_selection_changed = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: AccessPackageManagementController | None = None
        self._graph_connected = False
        self._users_read = False
        self._inventory_complete = False
        self._inventory_error: str | None = None
        self._inventory_user_signature: tuple[str, ...] | None = None
        self._delivered_counts: dict[str, int] = {}
        self._last_catalog_mode = AccessPackageSearchMode.LIVE
        self._last_catalog_rows: tuple = ()
        self._last_catalog_complete = True
        self._workflow = WorkflowOperationScope()
        self._search_operation_generation = 0
        self._inventory_operation_generation = 0

        back = QPushButton("← Access")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        subtitle = QLabel(
            "Resolve users, choose access packages and assignment policies, then "
            "review the changes in Action Center."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        self._step_indicator = WorkflowStepper(("Users", "Packages", "Review"))

        self._new_operation = QPushButton("Start new operation")
        self._new_operation.setObjectName("PrimaryAction")
        self._new_operation.clicked.connect(self.begin_new_operation)
        self._completed_banner = ResultBanner(
            "Last operation finished",
            "Review results in Action Center, then start a new operation when you are ready.",
            tone="info",
            trailing=self._new_operation,
        )
        self._completed_banner.hide()

        self._user_selector = BulkUserSelectorWidget()
        self._user_selector.set_table_expanded(True)
        self._user_selector.selection_changed.connect(self._on_user_selection_changed)

        self._users_page = QWidget()
        users_heading = QLabel("Users")
        users_heading.setObjectName("PageTitle")
        users_help = QLabel(
            "Paste display names, UPNs, emails or object IDs. "
            "Mono365 resolves them against current Microsoft Graph data."
        )
        users_help.setObjectName("Muted")
        users_help.setWordWrap(True)
        self._users_footer_status = QLabel("")
        self._users_footer_status.setObjectName("Muted")
        self._continue_users = QPushButton("Continue with 0 users →")
        self._continue_users.setObjectName("PrimaryAction")
        self._continue_users.setEnabled(False)
        self._continue_users.clicked.connect(self._continue_to_packages)
        users_footer = QHBoxLayout()
        users_footer.addWidget(self._users_footer_status, 1)
        users_footer.addWidget(self._continue_users)
        users_layout = QVBoxLayout(self._users_page)
        users_layout.setContentsMargins(0, 0, 0, 0)
        users_layout.addWidget(users_heading)
        users_layout.addWidget(users_help)
        users_layout.addWidget(self._user_selector, 1)
        users_layout.addLayout(users_footer)

        self._packages_page = QWidget()
        packages_heading = QLabel("Access Package changes")
        packages_heading.setObjectName("PageTitle")
        self._packages_user_count = QLabel("")
        self._packages_user_count.setObjectName("Muted")
        self._packages_user_names = QLabel("")
        self._packages_user_names.setObjectName("Muted")
        self._packages_user_names.hide()
        self._packages_chips = QWidget()
        self._packages_chip_row = QHBoxLayout(self._packages_chips)
        self._packages_chip_row.setContentsMargins(0, 0, 0, 0)
        self._packages_chip_row.setSpacing(8)
        self._change_users = QPushButton("← Change users")
        self._change_users.setFlat(True)
        self._change_users.clicked.connect(self._return_to_users_preserve_assign)
        header_row = QHBoxLayout()
        header_row.addWidget(self._packages_chips, 1)
        header_row.addWidget(self._change_users)

        self._assign_panel = _AssignPackagesPanel()
        self._assign_panel.setObjectName("AssignPackagesPanel")
        self._remove_panel = _RemovePackagesPanel()
        self._remove_panel.setObjectName("RemovePackagesPanel")
        self._assign_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._assign_panel.selection_changed.connect(self._on_package_selection_changed)
        self._remove_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._remove_panel.selection_changed.connect(self._on_package_selection_changed)
        self._assign_panel.live_search_requested.connect(self._on_live_search)
        self._assign_panel.live_search_cleared.connect(self._on_live_search_cleared)
        self._assign_panel.show_all_button.clicked.connect(self._start_show_all)
        self._assign_panel.show_unavailable_toggled.connect(
            self._rebuild_assign_visible_rows
        )

        panels = QHBoxLayout()
        panels.addWidget(self._assign_panel, 1)
        panels.addWidget(self._remove_panel, 1)

        self._packages_back_users = QPushButton("← Users")
        self._packages_back_users.clicked.connect(self._return_to_users_preserve_assign)
        self._packages_footer_summary = QLabel("")
        self._packages_footer_summary.setObjectName("Muted")
        self._scope_status = QLabel("")
        self._scope_status.setWordWrap(True)
        self._scope_status.setObjectName("Muted")
        self._review = QPushButton("Review Changes")
        self._review.setObjectName("PrimaryAction")
        self._review.setEnabled(False)
        self._review.clicked.connect(self._request_review)
        self._review_prepare_indicator = ReviewPrepareIndicator()
        packages_footer = QHBoxLayout()
        packages_footer.addWidget(self._packages_back_users)
        packages_footer.addWidget(self._packages_footer_summary, 1)
        packages_footer.addWidget(self._review)
        self._review_prepare = ReviewPrepareUI(
            self._review,
            self._review_prepare_indicator,
            scope_status=self._scope_status,
        )
        packages_layout = QVBoxLayout(self._packages_page)
        packages_layout.setContentsMargins(0, 0, 0, 0)
        packages_layout.addWidget(packages_heading)
        packages_layout.addWidget(self._packages_user_count)
        packages_layout.addWidget(self._packages_user_names)
        packages_layout.addLayout(header_row)
        packages_layout.addLayout(panels, 1)
        packages_layout.addWidget(self._scope_status)
        packages_layout.addWidget(self._review_prepare_indicator)
        packages_layout.addLayout(packages_footer)

        self._workflow_stack = QStackedWidget()
        self._workflow_stack.addWidget(self._users_page)
        self._workflow_stack.addWidget(self._packages_page)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(subtitle)
        layout.addWidget(self._step_indicator)
        layout.addWidget(self._completed_banner)
        layout.addWidget(self._workflow_stack, 1)
        self._assign_panel.set_search_enabled(False)
        self._remove_panel.set_inventory_enabled(False)
        self.show_users_page()

    @property
    def workflow_page(self) -> int:
        return self._workflow_stack.currentIndex()

    @property
    def workflow_phase(self) -> WorkflowPhase:
        return self._workflow.phase

    def workflow_blocks_fresh_entry(self) -> bool:
        return self._workflow.phase is WorkflowPhase.EXECUTING

    def begin_new_operation(self) -> None:
        if self._workflow.phase is WorkflowPhase.EXECUTING:
            return
        self._workflow.bump()
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._user_selector.clear_all()
        self._clear_package_state()
        self._assign_panel.clear_query_without_live_search()
        self._scope_status.clear()
        self._review_prepare.finish()
        self._completed_banner.hide()
        self._workflow.set_phase(WorkflowPhase.IDLE)
        self.show_users_page()

    def mark_workflow_editing(self) -> None:
        if self._workflow.phase is WorkflowPhase.EXECUTING:
            return
        self._workflow.set_phase(WorkflowPhase.EDITING)
        self._completed_banner.hide()

    def mark_workflow_preview(self) -> None:
        if self._workflow.phase is WorkflowPhase.EXECUTING:
            return
        self._workflow.set_phase(WorkflowPhase.PREVIEW)

    def mark_workflow_executing(self) -> None:
        self._workflow.set_phase(WorkflowPhase.EXECUTING)
        self._completed_banner.hide()

    def mark_workflow_completed(self) -> None:
        if self._workflow.phase is WorkflowPhase.IDLE:
            return
        self._workflow.set_phase(WorkflowPhase.COMPLETED)
        self._completed_banner.show()

    @property
    def selection_ready(self) -> bool:
        user_count = self._user_selector.selected_action_user_count()
        assign_keys = self._assign_panel.selected_assign_keys
        remove_ids = self._remove_panel.selected_package_ids
        if user_count < 1 or (not assign_keys and not remove_ids):
            return False
        if not self._graph_connected or not self._users_read:
            return False
        if remove_ids and (not self._inventory_complete or self._inventory_error):
            return False
        try:
            validate_mutual_exclusion(
                frozenset(key[0] for key in assign_keys),
                frozenset(remove_ids),
            )
        except ValueError:
            return False
        return True

    def bind_services(
        self,
        graph,
        controller: AccessPackageManagementController,
        *,
        user_resolver: UpnResolverController,
    ) -> None:
        self._controller = controller
        self._user_selector.bind_controller(user_resolver)
        controller.search_completed.connect(self._search_completed)
        controller.search_failed.connect(self._search_failed)
        controller.inventory_completed.connect(self._inventory_completed)
        controller.inventory_failed.connect(self._inventory_failed)
        controller.inventory_progress.connect(self._inventory_progress)
        self._update_packages_policy()

    def show_users_page(self) -> None:
        self._workflow_stack.setCurrentIndex(WORKFLOW_PAGE_USERS)
        self._step_indicator.set_active(WORKFLOW_PAGE_USERS)
        self._user_selector.set_table_expanded(True)
        self._update_users_continue_state()

    def show_packages_page(self) -> None:
        self._workflow_stack.setCurrentIndex(WORKFLOW_PAGE_PACKAGES)
        self._step_indicator.set_active(WORKFLOW_PAGE_PACKAGES)
        self._update_packages_header()
        self._update_footer_summary()

    def focus_users_input(self) -> None:
        self.show_users_page()
        self._user_selector.focus_input()

    def on_page_hidden(self) -> None:
        self._assign_panel.stop_live_search_timer()
        self._user_selector.invalidate_pending()
        if self._controller is not None:
            self._controller.invalidate_pending()

    def set_graph_policy(
        self,
        *,
        connected: bool,
        users_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        self._graph_connected = connected
        self._users_read = users_read
        self._user_selector.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=graph_generation,
            tenant_id=tenant_id,
        )
        if not connected or not users_read:
            self._assign_panel.stop_live_search_timer()
            if self._controller is not None:
                self._controller.invalidate_pending()
            self._clear_package_state()
            self.show_users_page()
        self._update_packages_policy()
        self._update_users_continue_state()
        self._update_footer_summary()

    def _clear_package_state(self) -> None:
        self._assign_panel.clear_visible_results()
        self._assign_panel.clear_selections()
        self._last_catalog_rows = ()
        self._remove_panel.clear_inventory()
        self._inventory_complete = False
        self._inventory_error = None
        self._inventory_user_signature = None
        self._delivered_counts = {}

    def _continue_to_packages(self) -> None:
        if not self._user_selector.has_confirmed_selected_users():
            return
        identities = self._user_selector.build_target_identities()
        signature = user_set_signature(identities)
        if signature != self._inventory_user_signature:
            self._remove_panel.clear_selections()
            self._inventory_complete = False
            self._inventory_error = None
            self._remove_panel.clear_inventory()
            self._inventory_user_signature = signature
            self._start_inventory_load(identities)
        self.show_packages_page()

    def _return_to_users_preserve_assign(self) -> None:
        self.show_users_page()

    def _start_inventory_load(self, identities: tuple[TargetIdentity, ...]) -> None:
        if self._controller is None:
            return
        self._inventory_operation_generation = self._workflow.generation
        self._remove_panel.set_inventory_enabled(False)
        self._remove_panel.set_progress(0, len(identities))
        try:
            self._controller.load_inventory(identities)
        except ValueError as error:
            self._inventory_complete = False
            self._inventory_error = str(error)
            self._remove_panel.set_union_rows((), complete=False, error=str(error))

    def _on_user_selection_changed(self) -> None:
        if self._workflow.phase not in {
            WorkflowPhase.EXECUTING,
            WorkflowPhase.COMPLETED,
        }:
            self.mark_workflow_editing()
        self._update_users_continue_state()
        if self.workflow_page == WORKFLOW_PAGE_PACKAGES:
            self._update_packages_header()
        self.user_selection_changed.emit()

    def _update_users_continue_state(self) -> None:
        count = self._user_selector.selected_action_user_count()
        unresolved = self._user_selector.unresolved_input_count()
        noun = "user" if count == 1 else "users"
        self._continue_users.setText(f"Continue with {count} {noun} →")
        self._continue_users.setEnabled(count > 0)
        status_parts: list[str] = []
        if count:
            status_parts.append(f"{count} users selected")
        if unresolved:
            status_parts.append(f"{unresolved} unresolved inputs will be excluded")
        self._users_footer_status.setText(" · ".join(status_parts))

    def _update_packages_header(self) -> None:
        identities = self._user_selector.build_target_identities()
        count = len(identities)
        self._packages_user_count.setText(f"{count} users selected")
        self._packages_user_names.setText(_format_user_summary(identities))
        self._refresh_user_chips(identities)

    def _refresh_user_chips(self, identities: tuple[TargetIdentity, ...]) -> None:
        while self._packages_chip_row.count():
            item = self._packages_chip_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for identity in identities[:3]:
            self._packages_chip_row.addWidget(
                SelectionChip(
                    identity.display_label,
                    tooltip=identity.primary_identifier or identity.display_label,
                )
            )
        extra = len(identities) - 3
        if extra > 0:
            self._packages_chip_row.addWidget(SelectionChip(f"+{extra} more"))
        self._packages_chip_row.addStretch(1)

    def _update_packages_policy(self) -> None:
        enabled = (
            self._graph_connected
            and self._users_read
            and self._controller is not None
            and self._user_selector.has_confirmed_selected_users()
        )
        self._assign_panel.set_search_enabled(enabled)
        inventory_ok = (
            enabled
            and self._inventory_complete
            and self._inventory_error is None
        )
        self._remove_panel.set_inventory_enabled(inventory_ok)

    def _on_live_search(self, query: str) -> None:
        if self._controller is None:
            return
        self._search_operation_generation = self._workflow.generation
        self._last_catalog_mode = AccessPackageSearchMode.LIVE
        self._assign_panel.set_searching_status(query)
        try:
            self._controller.search(query)
        except ValueError as error:
            self._assign_panel._status.setText(str(error))

    def _on_live_search_cleared(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._assign_panel.clear_visible_results()

    def _start_show_all(self) -> None:
        if self._controller is None:
            return
        self._search_operation_generation = self._workflow.generation
        self._last_catalog_mode = AccessPackageSearchMode.SHOW_ALL
        self._assign_panel.stop_live_search_timer()
        self._controller.invalidate_pending()
        self._assign_panel.clear_query_without_live_search()
        self._assign_panel.set_loading_all()
        try:
            self._controller.show_all()
        except ValueError as error:
            self._assign_panel._status.setText(str(error))

    def _search_completed(self, payload: object) -> None:
        if not isinstance(payload, AccessPackageSearchPayload):
            return
        if not self._workflow.accept(self._search_operation_generation):
            return
        if payload.mode is AccessPackageSearchMode.LIVE:
            current = self._assign_panel.query.strip().casefold()
            if payload.query.strip().casefold() != current:
                return
        self._last_catalog_mode = payload.mode
        self._last_catalog_rows = payload.catalog_rows
        self._last_catalog_complete = payload.complete
        self._apply_catalog_payload(payload.catalog_rows, complete=payload.complete)

    def _search_failed(self, message: str) -> None:
        self._assign_panel._status.setText(message)

    def _apply_catalog_payload(
        self,
        catalog: tuple,
        *,
        complete: bool,
    ) -> None:
        identities = self._user_selector.build_target_identities()
        rows = assign_rows_from_catalog(
            catalog,
            show_unavailable=self._assign_panel.show_unavailable_policies,
            delivered_counts=self._delivered_counts,
            selected_user_count=len(identities),
        )
        self._assign_panel.populate_rows(rows, complete=complete)
        self._sync_mutual_exclusion()

    def _rebuild_assign_visible_rows(self) -> None:
        if not self._last_catalog_rows:
            return
        self._apply_catalog_payload(
            self._last_catalog_rows,
            complete=self._last_catalog_complete,
        )

    def _inventory_completed(self, payload: object) -> None:
        if not isinstance(payload, AccessPackageInventoryPayload):
            return
        if not self._workflow.accept(self._inventory_operation_generation):
            return
        if payload.user_signature != self._inventory_user_signature:
            return
        self._inventory_complete = payload.complete
        self._inventory_error = payload.error
        self._delivered_counts = delivered_counts_by_package(
            payload.users,
            payload.per_user_assignments,
        )
        self._remove_panel.set_union_rows(
            payload.union_rows,
            complete=payload.complete,
            error=payload.error,
        )
        self._update_packages_policy()
        self._rebuild_assign_from_last_search_if_needed()
        self._sync_mutual_exclusion()
        self._update_footer_summary()

    def _inventory_failed(self, message: str) -> None:
        self._inventory_complete = False
        self._inventory_error = message
        self._remove_panel.set_union_rows((), complete=False, error=message)
        self._update_packages_policy()
        self._update_footer_summary()

    def _inventory_progress(self, completed: int, total: int) -> None:
        self._remove_panel.set_progress(completed, total)

    def _rebuild_assign_from_last_search_if_needed(self) -> None:
        if self._assign_panel._visible_rows:
            self._rebuild_assign_visible_rows()

    def _sync_mutual_exclusion(self) -> None:
        remove_ids = frozenset(self._remove_panel.selected_package_ids)
        assign_packages = frozenset(self._assign_panel.selected_package_ids)
        self._assign_panel.set_blocked_package_ids(remove_ids)
        self._remove_panel.set_blocked_package_ids(assign_packages)
        self._update_footer_summary()

    def _update_footer_summary(self) -> None:
        user_count = self._user_selector.selected_action_user_count()
        assign_count = len(self._assign_panel.selected_assign_keys)
        remove_count = len(self._remove_panel.selected_package_ids)
        self._packages_footer_summary.setText(
            f"{user_count} users · Assign {assign_count} · Remove {remove_count}"
        )
        if self._review_prepare.is_preparing():
            self._review.setEnabled(False)
            return
        self._review.setEnabled(self.selection_ready)

    def is_review_preparing(self) -> bool:
        return self._review_prepare.is_preparing()

    def finish_review_prepare(self, error: str | None = None) -> None:
        self._review_prepare.finish(error)
        self._update_footer_summary()

    def _on_package_selection_changed(self) -> None:
        self._sync_mutual_exclusion()
        self.package_selection_changed.emit()

    def _request_review(self) -> None:
        if self._review_prepare.is_preparing():
            return
        if not self.selection_ready:
            return
        targets = self._user_selector.build_target_identities()
        if not targets:
            self._scope_status.setText("Select at least one confirmed user.")
            return
        self._review_prepare.begin(
            "Checking users, access packages and policies…",
        )
        self.mark_workflow_preview()
        self.review_prepare_requested.emit(
            targets,
            self._assign_panel.selected_assign_keys_ordered(),
            self._remove_panel.selected_package_ids,
        )
