"""Manage direct group memberships — internal Users → Memberships workflow."""

from __future__ import annotations

from PyQt6.QtCore import QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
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

from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.ui.bulk_user_selector import BulkUserSelectorWidget
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.ui.group_management_state import (
    GroupSearchCompletedPayload,
    GroupSearchController,
    GroupSearchPanel,
    GroupSearchRow,
)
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

_GROUP_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_ELIGIBILITY_ROLE = Qt.ItemDataRole.UserRole + 2
_MEMBERSHIP_TABLE_MIN_HEIGHT = 330
LIVE_GROUP_SEARCH_DEBOUNCE_MS = 300
_EMPTY_SEARCH_STATUS = "Type to search groups."

WORKFLOW_PAGE_USERS = 0
WORKFLOW_PAGE_MEMBERSHIPS = 1


class _GroupSelectionPanel(WorkPanel):
    selection_changed = pyqtSignal()
    live_search_requested = pyqtSignal(str)
    live_search_cleared = pyqtSignal()

    def __init__(
        self,
        title: str,
        *,
        accent: str,
        icon_name: str,
        column_layout_settings_key: str,
        parent: QWidget | None = None,
        debounce_ms: int = LIVE_GROUP_SEARCH_DEBOUNCE_MS,
    ) -> None:
        super().__init__(title, accent=accent, icon_name=icon_name, parent=parent)
        self._selected: set[str] = set()
        self._selected_order: list[str] = []
        self._exchange_group_ids: set[str] = set()
        self._blocked: set[str] = set()
        self._populating = False
        self._debounce_ms = debounce_ms

        self._query = QLineEdit()
        self._query.setPlaceholderText("Search groups…")
        self._show_all = QPushButton("Show all")
        self._status = QLabel(_EMPTY_SEARCH_STATUS)
        self._status.setWordWrap(True)
        self._status.setObjectName("Muted")
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.timeout.connect(self._on_debounce_timeout)
        self._query.textEdited.connect(self._on_query_edited)
        self._query.returnPressed.connect(self._flush_live_search)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(
            ["Select", "Group", "Type", "Manage status"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        attach_table_column_layout(
            self._table,
            settings_key=column_layout_settings_key,
            columns=(
                checkbox_column(),
                TableColumnSpec(default_width=200),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=72),
                TableColumnSpec(default_width=140),
            ),
        )
        self._configure_membership_table(True)

        search_row = QHBoxLayout()
        search_row.addWidget(self._query, 1)
        search_row.addWidget(self._show_all)

        layout = self.body()
        layout.addLayout(search_row)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)

    def _configure_membership_table(self, workspace: bool) -> None:
        if workspace:
            self._table.setMinimumHeight(_MEMBERSHIP_TABLE_MIN_HEIGHT)
            policy = QSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Expanding,
            )
            self._table.setSizePolicy(policy)
        else:
            self._table.setMinimumHeight(0)
            policy = QSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred,
            )
            self._table.setSizePolicy(policy)

    @property
    def show_all_button(self) -> QPushButton:
        return self._show_all

    @property
    def query(self) -> str:
        return self._query.text()

    @property
    def selected_group_ids(self) -> tuple[str, ...]:
        return tuple(self._selected_order)

    def clear_selections(self) -> None:
        self._selected.clear()
        self._selected_order.clear()
        self._exchange_group_ids.clear()
        self._refresh_checks()

    def set_search_enabled(self, enabled: bool) -> None:
        self._show_all.setEnabled(enabled)
        self._query.setEnabled(enabled)
        if not enabled:
            self.stop_live_search_timer()

    def stop_live_search_timer(self) -> None:
        self._debounce.stop()

    def flush_pending_live_search(self) -> None:
        """Run pending debounced search immediately (tests / Enter)."""
        self._debounce.stop()
        self._on_debounce_timeout()

    def clear_query_without_live_search(self) -> None:
        self.stop_live_search_timer()
        with QSignalBlocker(self._query):
            self._query.clear()

    def set_searching_status(self, query: str) -> None:
        self._status.setText(f'Searching for "{query}"…')

    def _on_query_edited(self, _text: str) -> None:
        needle = self._query.text().strip()
        if not needle:
            self.stop_live_search_timer()
            self.live_search_cleared.emit()
            return
        self._debounce.start(self._debounce_ms)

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

    def set_blocked_ids(self, blocked: frozenset[str]) -> None:
        self._blocked = {value.casefold() for value in blocked}
        self._refresh_checks()

    def set_loading_all(self) -> None:
        self._status.setText("Loading all groups…")

    def populate_rows(self, rows: tuple[GroupSearchRow, ...], *, complete: bool) -> None:
        self._populating = True
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            if row.executable_now:
                check = QTableWidgetItem("")
                check.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsSelectable
                )
                check.setCheckState(
                    Qt.CheckState.Checked
                    if row.group_id in self._selected
                    else Qt.CheckState.Unchecked
                )
                if row.group_id.casefold() in self._blocked:
                    check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    check.setCheckState(Qt.CheckState.Unchecked)
                self._table.setItem(row_index, 0, check)
            else:
                placeholder = QTableWidgetItem("—")
                placeholder.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self._table.setItem(row_index, 0, placeholder)
            name_item = QTableWidgetItem(row.display_name)
            name_item.setData(_GROUP_ID_ROLE, row.group_id)
            name_item.setData(_ELIGIBILITY_ROLE, row.eligibility)
            self._table.setItem(row_index, 1, name_item)
            self._table.setItem(row_index, 2, QTableWidgetItem(row.status_label))
            self._table.setItem(row_index, 3, QTableWidgetItem(row.classification_label))
        self._populating = False
        if not rows:
            self._status.setText("No groups found.")
            return
        suffix = "" if complete else " · Results may be incomplete."
        self._status.setText(f"{len(rows)} groups returned.{suffix}")

    def clear_visible_results(self) -> None:
        """Clear table rows only; selections remain authoritative."""
        self._table.setRowCount(0)
        self._status.setText(_EMPTY_SEARCH_STATUS)

    def clear_results(self) -> None:
        self.clear_visible_results()

    def prune_exchange_selections(self) -> bool:
        removed = False
        for group_id in list(self._selected_order):
            if group_id.casefold() in {
                value.casefold() for value in self._exchange_group_ids
            }:
                self._remove_selection(group_id)
                removed = True
        if removed:
            self._refresh_checks()
            self.selection_changed.emit()
        return removed

    def _remove_selection(self, group_id: str) -> None:
        self._selected.discard(group_id)
        self._exchange_group_ids.discard(group_id)
        try:
            self._selected_order.remove(group_id)
        except ValueError:
            pass

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        name_item = self._table.item(item.row(), 1)
        if name_item is None:
            return
        group_id = name_item.data(_GROUP_ID_ROLE)
        if not isinstance(group_id, str):
            return
        eligibility = name_item.data(_ELIGIBILITY_ROLE)
        key = group_id.casefold()
        if item.checkState() is Qt.CheckState.Checked:
            if key in self._blocked:
                self._populating = True
                item.setCheckState(Qt.CheckState.Unchecked)
                self._populating = False
                return
            if group_id not in self._selected:
                self._selected_order.append(group_id)
            self._selected.add(group_id)
            if eligibility is GroupCopyEligibility.EXCHANGE_MANAGED:
                self._exchange_group_ids.add(group_id)
        else:
            self._remove_selection(group_id)
        self.selection_changed.emit()

    def _refresh_checks(self) -> None:
        self._populating = True
        for row in range(self._table.rowCount()):
            check = self._table.item(row, 0)
            name_item = self._table.item(row, 1)
            if check is None or name_item is None:
                continue
            group_id = name_item.data(_GROUP_ID_ROLE)
            if not isinstance(group_id, str):
                continue
            key = group_id.casefold()
            if key in self._blocked:
                if check.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    check.setCheckState(Qt.CheckState.Unchecked)
                self._remove_selection(group_id)
        self._populating = False


def _format_user_summary(identities: tuple[TargetIdentity, ...]) -> str:
    names = [identity.display_label for identity in identities]
    if not names:
        return ""
    if len(names) <= 3:
        return " · ".join(names)
    extra = len(names) - 3
    return f"{names[0]} · {names[1]} · {names[2]} · +{extra} more"


def _user_summary_tooltip(identities: tuple[TargetIdentity, ...]) -> str:
    lines: list[str] = []
    for identity in identities:
        upn = identity.primary_identifier or identity.display_label
        lines.append(upn)
    return "\n".join(lines)


class ManageGroupMembershipsView(QWidget):
    back_requested = pyqtSignal()
    review_prepare_requested = pyqtSignal(object, object, object)
    user_selection_changed = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: GroupSearchController | None = None
        self._graph_connected = False
        self._users_read = False
        self._exchange_executable = False
        self._workflow = WorkflowOperationScope()
        self._search_operation_generation = 0

        back = QPushButton("← Access")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        subtitle = QLabel(
            "Resolve users, then add or remove direct group memberships. "
            "The same group cannot appear in both lists. Additions run before removals."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        self._step_indicator = WorkflowStepper(("Users", "Memberships", "Review"))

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
        self._user_selector.cleared.connect(self._on_users_cleared)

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
        self._users_footer_status.setWordWrap(True)
        self._continue_users = QPushButton("Continue with 0 users →")
        self._continue_users.setObjectName("PrimaryAction")
        self._continue_users.setEnabled(False)
        self._continue_users.clicked.connect(self._continue_to_memberships)
        users_footer = QHBoxLayout()
        users_footer.addWidget(self._users_footer_status, 1)
        users_footer.addWidget(self._continue_users)
        users_layout = QVBoxLayout(self._users_page)
        users_layout.setContentsMargins(0, 0, 0, 0)
        users_layout.addWidget(users_heading)
        users_layout.addWidget(users_help)
        users_layout.addWidget(self._user_selector, 1)
        users_layout.addLayout(users_footer)

        self._memberships_page = QWidget()
        members_heading = QLabel("Membership changes")
        members_heading.setObjectName("PageTitle")
        self._members_user_count = QLabel("")
        self._members_user_count.setObjectName("Muted")
        self._members_user_names = QLabel("")
        self._members_user_names.setObjectName("Muted")
        self._members_user_names.hide()
        self._members_chips = QWidget()
        self._members_chip_row = QHBoxLayout(self._members_chips)
        self._members_chip_row.setContentsMargins(0, 0, 0, 0)
        self._members_chip_row.setSpacing(8)
        self._change_users = QPushButton("← Change users")
        self._change_users.setFlat(True)
        self._change_users.clicked.connect(self.show_users_page)
        members_header = QHBoxLayout()
        members_header.addWidget(self._members_chips, 1)
        members_header.addWidget(self._change_users)
        self._add_panel = _GroupSelectionPanel(
            "Add groups",
            accent=COLORS["teal"],
            icon_name="plus",
            column_layout_settings_key="views.manage_group_memberships.add",
        )
        self._add_panel.setObjectName("AddGroupsPanel")
        self._remove_panel = _GroupSelectionPanel(
            "Remove groups",
            accent=COLORS["accent_secondary"],
            icon_name="minus",
            column_layout_settings_key="views.manage_group_memberships.remove",
        )
        self._remove_panel.setObjectName("RemoveGroupsPanel")
        self._add_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._remove_panel.selection_changed.connect(self._sync_mutual_exclusion)
        panels = QHBoxLayout()
        panels.addWidget(self._add_panel, 1)
        panels.addWidget(self._remove_panel, 1)
        self._members_back_users = QPushButton("← Users")
        self._members_back_users.clicked.connect(self.show_users_page)
        self._members_review_summary = QLabel("")
        self._members_review_summary.setObjectName("Muted")
        self._scope_status = QLabel("")
        self._scope_status.setWordWrap(True)
        self._scope_status.setObjectName("Muted")
        self._review = QPushButton("Review Changes")
        self._review.setObjectName("PrimaryAction")
        self._review.setEnabled(False)
        self._review.clicked.connect(self._request_review)
        self._review_prepare_indicator = ReviewPrepareIndicator()
        members_footer = QHBoxLayout()
        members_footer.addWidget(self._members_back_users)
        members_footer.addWidget(self._members_review_summary, 1)
        members_footer.addWidget(self._review)
        self._review_prepare = ReviewPrepareUI(
            self._review,
            self._review_prepare_indicator,
            scope_status=self._scope_status,
        )
        members_layout = QVBoxLayout(self._memberships_page)
        members_layout.setContentsMargins(0, 0, 0, 0)
        members_layout.addWidget(members_heading)
        members_layout.addWidget(self._members_user_count)
        members_layout.addWidget(self._members_user_names)
        members_layout.addLayout(members_header)
        members_layout.addLayout(panels, 1)
        members_layout.addWidget(self._scope_status)
        members_layout.addWidget(self._review_prepare_indicator)
        members_layout.addLayout(members_footer)

        self._workflow_stack = QStackedWidget()
        self._workflow_stack.addWidget(self._users_page)
        self._workflow_stack.addWidget(self._memberships_page)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(subtitle)
        layout.addWidget(self._step_indicator)
        layout.addWidget(self._completed_banner)
        layout.addWidget(self._workflow_stack, 1)
        self._add_panel.set_search_enabled(False)
        self._remove_panel.set_search_enabled(False)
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
        self._clear_group_selections()
        self._add_panel.clear_query_without_live_search()
        self._remove_panel.clear_query_without_live_search()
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

    def bind_services(
        self,
        graph: GraphSessionService,
        group_search: GroupSearchController,
        *,
        user_resolver: UpnResolverController,
    ) -> None:
        self._controller = group_search
        self._user_selector.bind_controller(user_resolver)
        self._add_panel.live_search_requested.connect(
            lambda query: self._on_live_search(GroupSearchPanel.ADD, query)
        )
        self._add_panel.live_search_cleared.connect(
            lambda: self._on_live_search_cleared(GroupSearchPanel.ADD)
        )
        self._add_panel.show_all_button.clicked.connect(
            lambda: self._start_show_all(GroupSearchPanel.ADD)
        )
        self._remove_panel.live_search_requested.connect(
            lambda query: self._on_live_search(GroupSearchPanel.REMOVE, query)
        )
        self._remove_panel.live_search_cleared.connect(
            lambda: self._on_live_search_cleared(GroupSearchPanel.REMOVE)
        )
        self._remove_panel.show_all_button.clicked.connect(
            lambda: self._start_show_all(GroupSearchPanel.REMOVE)
        )
        group_search.search_completed.connect(self._search_completed)
        group_search.search_failed.connect(self._search_failed)
        self._update_groups_policy()

    def show_users_page(self) -> None:
        self._workflow_stack.setCurrentIndex(WORKFLOW_PAGE_USERS)
        self._step_indicator.set_active(WORKFLOW_PAGE_USERS)
        self._user_selector.set_table_expanded(True)
        self._update_users_continue_state()

    def show_memberships_page(self) -> None:
        self._workflow_stack.setCurrentIndex(WORKFLOW_PAGE_MEMBERSHIPS)
        self._step_indicator.set_active(WORKFLOW_PAGE_MEMBERSHIPS)
        self._update_membership_header()
        self._update_review_state()

    def focus_users_input(self) -> None:
        self.show_users_page()
        self._user_selector.focus_input()

    def on_page_hidden(self) -> None:
        self._add_panel.stop_live_search_timer()
        self._remove_panel.stop_live_search_timer()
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
            self._add_panel.stop_live_search_timer()
            self._remove_panel.stop_live_search_timer()
            if self._controller is not None:
                self._controller.invalidate_pending()
            self._clear_group_selections()
            self.show_users_page()
        elif self._user_selector._batch_stale:
            self._add_panel.stop_live_search_timer()
            self._remove_panel.stop_live_search_timer()
            if self._controller is not None:
                self._controller.invalidate_pending()
        elif self._user_selector._batch_stale:
            self.show_users_page()
        self._update_groups_policy()
        self._update_users_continue_state()
        self._update_review_state()

    def set_exchange_executable(self, executable: bool) -> None:
        if self._exchange_executable and not executable:
            cleared = (
                self._add_panel.prune_exchange_selections()
                or self._remove_panel.prune_exchange_selections()
            )
            if cleared:
                self._scope_status.setText(
                    "Exchange-managed selections were cleared because "
                    "Exchange Online disconnected."
                )
                self._sync_mutual_exclusion()
        self._exchange_executable = executable
        self._update_review_state()

    def _continue_to_memberships(self) -> None:
        if not self._user_selector.has_confirmed_selected_users():
            return
        self.show_memberships_page()

    def _clear_group_selections(self) -> None:
        self._add_panel.clear_selections()
        self._remove_panel.clear_selections()
        self._add_panel.clear_results()
        self._remove_panel.clear_results()

    def _on_user_selection_changed(self) -> None:
        if self._workflow.phase not in {
            WorkflowPhase.EXECUTING,
            WorkflowPhase.COMPLETED,
        }:
            self.mark_workflow_editing()
        if (
            self._user_selector._batch_stale
            and self.workflow_page == WORKFLOW_PAGE_MEMBERSHIPS
        ):
            self.show_users_page()
        self._update_groups_policy()
        self._update_users_continue_state()
        if self.workflow_page == WORKFLOW_PAGE_MEMBERSHIPS:
            self._update_membership_header()
        self._update_review_state()
        self.user_selection_changed.emit()

    def _on_users_cleared(self) -> None:
        self._clear_group_selections()
        self._scope_status.clear()
        self.show_users_page()
        self._update_users_continue_state()
        self._update_review_state()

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

    def _update_membership_header(self) -> None:
        identities = self._user_selector.build_target_identities()
        count = len(identities)
        self._members_user_count.setText(f"{count} users selected")
        summary = _format_user_summary(identities)
        self._members_user_names.setText(summary)
        self._members_user_names.setToolTip(_user_summary_tooltip(identities))
        self._refresh_user_chips(identities)
        unresolved = self._user_selector.unresolved_input_count()
        if unresolved:
            self._scope_status.setText(f"{unresolved} unresolved inputs excluded")
        elif self._scope_status.text().startswith(
            ("Selected users:", "Select at least")
        ):
            self._scope_status.clear()

    def _refresh_user_chips(self, identities: tuple[TargetIdentity, ...]) -> None:
        while self._members_chip_row.count():
            item = self._members_chip_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        visible = identities[:3]
        for identity in visible:
            chip = SelectionChip(
                identity.display_label,
                tooltip=identity.primary_identifier or identity.display_label,
            )
            self._members_chip_row.addWidget(chip)
        extra = len(identities) - 3
        if extra > 0:
            self._members_chip_row.addWidget(
                SelectionChip(f"+{extra} more", tooltip=_user_summary_tooltip(identities))
            )
        self._members_chip_row.addStretch(1)

    def _update_groups_policy(self) -> None:
        enabled = (
            self._graph_connected
            and self._users_read
            and self._controller is not None
            and self._user_selector.has_confirmed_selected_users()
        )
        self._add_panel.set_search_enabled(enabled)
        self._remove_panel.set_search_enabled(enabled)

    def _panel_view(self, panel: GroupSearchPanel) -> _GroupSelectionPanel:
        return self._add_panel if panel is GroupSearchPanel.ADD else self._remove_panel

    def _on_live_search(self, panel: GroupSearchPanel, query: str) -> None:
        if self._controller is None:
            return
        self._search_operation_generation = self._workflow.generation
        panel_view = self._panel_view(panel)
        panel_view.set_searching_status(query)
        try:
            self._controller.search(panel, query)
        except ValueError as error:
            panel_view._status.setText(str(error))

    def _on_live_search_cleared(self, panel: GroupSearchPanel) -> None:
        if self._controller is not None:
            self._controller.invalidate_panel(panel)
        self._panel_view(panel).clear_visible_results()

    def _start_show_all(self, panel: GroupSearchPanel) -> None:
        if self._controller is None:
            return
        self._search_operation_generation = self._workflow.generation
        panel_view = self._panel_view(panel)
        panel_view.stop_live_search_timer()
        self._controller.invalidate_panel(panel)
        panel_view.clear_query_without_live_search()
        panel_view.set_loading_all()
        try:
            self._controller.show_all(panel)
        except ValueError as error:
            panel_view._status.setText(str(error))

    def _search_completed(self, payload: object) -> None:
        if not isinstance(payload, GroupSearchCompletedPayload):
            return
        if not self._workflow.accept(self._search_operation_generation):
            return
        panel = self._panel_view(payload.panel)
        if payload.query.strip():
            current = panel.query.strip().casefold()
            if payload.query.strip().casefold() != current:
                return
        panel.populate_rows(payload.rows, complete=payload.complete)
        self._sync_mutual_exclusion()

    def _search_failed(self, panel: object, message: str) -> None:
        if panel is GroupSearchPanel.ADD:
            self._add_panel._status.setText(message)
        elif panel is GroupSearchPanel.REMOVE:
            self._remove_panel._status.setText(message)

    def _sync_mutual_exclusion(self) -> None:
        self._add_panel.set_blocked_ids(frozenset(self._remove_panel.selected_group_ids))
        self._remove_panel.set_blocked_ids(frozenset(self._add_panel.selected_group_ids))
        self._update_review_state()

    def _update_review_state(self) -> None:
        user_count = self._user_selector.selected_action_user_count()
        add_count = len(self._add_panel.selected_group_ids)
        remove_count = len(self._remove_panel.selected_group_ids)
        unresolved = self._user_selector.unresolved_input_count()
        parts = [
            f"{user_count} users",
            f"Add {add_count} groups",
            f"Remove {remove_count} groups",
        ]
        self._members_review_summary.setText(" · ".join(parts))
        if unresolved and self.workflow_page == WORKFLOW_PAGE_MEMBERSHIPS:
            if not self._scope_status.text():
                self._scope_status.setText(f"{unresolved} unresolved inputs excluded")
        if self._review_prepare.is_preparing():
            self._review.setEnabled(False)
            return
        has_groups = bool(add_count or remove_count)
        self._review.setEnabled(
            user_count > 0
            and has_groups
            and self._graph_connected
            and self._users_read
        )

    def is_review_preparing(self) -> bool:
        return self._review_prepare.is_preparing()

    def finish_review_prepare(self, error: str | None = None) -> None:
        self._review_prepare.finish(error)
        self._update_review_state()

    def _request_review(self) -> None:
        if self._review_prepare.is_preparing():
            return
        targets = self._user_selector.build_target_identities()
        if not targets:
            self._scope_status.setText("Select at least one confirmed user.")
            return
        self._review_prepare.begin()
        self.mark_workflow_preview()
        self.review_prepare_requested.emit(
            targets,
            self._add_panel.selected_group_ids,
            self._remove_panel.selected_group_ids,
        )
