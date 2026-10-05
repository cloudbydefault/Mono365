"""Distribution List Membership studio — add/remove members (v0.24)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QKeyEvent
from PyQt6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.distribution_list_membership import (
    ADD_MEMBER_LABEL,
    ALREADY_MEMBER_LABEL,
    ALREADY_NOT_MEMBER_LABEL,
    CONFIRMATION_TOKEN,
    DYNAMIC_GROUP_UNSUPPORTED,
    DistributionListGroup,
    DistributionListMembershipChangeKind,
    DistributionListMembershipScope,
    group_selection_key,
)
from mono365.actions.distribution_list_membership_preview import satisfied_state_message
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.exchange.distribution_group_permissions import group_type_label
from mono365.exchange.models import ExchangeDistributionGroupSearchResult
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.session import GraphSessionService
from mono365.ui.exchange_delegate_search_state import ExchangeDelegateSearchController
from mono365.ui.exchange_delegate_selector import ExchangeDelegateSelectorWidget
from mono365.ui.exchange_distribution_group_search_state import (
    LIVE_DISTRIBUTION_GROUP_SEARCH_DEBOUNCE_MS,
    LIVE_DISTRIBUTION_GROUP_SEARCH_MIN_CHARS,
    ExchangeDistributionGroupSearchController,
    ExchangeDistributionGroupSearchPayload,
)

STUDIO_PAGE_GROUPS = 0
STUDIO_PAGE_USERS = 1
STUDIO_PAGE_REVIEW = 2
STUDIO_PAGE_RESULTS = 3

EAC_MEMBERS_NOTE = (
    "Members can be viewed in Exchange Admin Center under Recipients → Groups → "
    "<group> → Members."
)


@dataclass(frozen=True, slots=True)
class DistributionListMembershipReviewRequest:
    add_groups: tuple[DistributionListGroup, ...]
    remove_groups: tuple[DistributionListGroup, ...]
    user_identities: tuple

    @property
    def groups(self) -> tuple[DistributionListGroup, ...]:
        return (*self.add_groups, *self.remove_groups)


class _MembershipStepIndicator(QWidget):
    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: list[QLabel] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(20)
        for text in (
            "1 · Distribution lists",
            "2 · Users",
            "3 · Review",
            "4 · Results",
        ):
            label = QLabel(text)
            self._labels.append(label)
            row.addWidget(label)
        row.addStretch()
        self.set_active(STUDIO_PAGE_GROUPS)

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


class _DlGroupPanel(QGroupBox):
    selection_changed = pyqtSignal()

    def __init__(self, title: str, *, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self._hits: list[ExchangeDistributionGroupSearchResult] = []
        self._selected_keys: list[str] = []
        self._blocked_keys: set[str] = set()
        self._search: ExchangeDistributionGroupSearchController | None = None
        self._list_all_loading = False
        self._remember = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(LIVE_DISTRIBUTION_GROUP_SEARCH_DEBOUNCE_MS)
        self._timer.timeout.connect(self._run_search)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText(
            "Search distribution lists by name, alias, or email…"
        )
        self.search_box.textChanged.connect(lambda _text: self._timer.start())
        self.show_all_button = QPushButton("Show all")
        self.show_all_button.clicked.connect(self._on_show_all)
        search_row = QHBoxLayout()
        search_row.addWidget(self.search_box, 1)
        search_row.addWidget(self.show_all_button)
        self.selected_summary = QLabel("0 distribution lists selected")
        self.selected_summary.setObjectName("Muted")
        self.selected_summary.setWordWrap(True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Select", "Display name", "Type", "Primary SMTP"]
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._selection_changed)
        self.status = QLabel("Search for a distribution list or choose Show all.")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(search_row)
        layout.addWidget(self.selected_summary)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.status)

    def bind_search(
        self,
        search: ExchangeDistributionGroupSearchController,
        remember,
    ) -> None:
        self._search = search
        self._remember = remember
        search.search_completed.connect(self._on_search_completed)
        search.search_failed.connect(self._on_search_failed)

    @property
    def selected_keys(self) -> tuple[str, ...]:
        return tuple(self._selected_keys)

    @property
    def list_all_loading(self) -> bool:
        return self._list_all_loading

    def set_controls_enabled(self, enabled: bool) -> None:
        self.search_box.setEnabled(enabled)
        self.show_all_button.setEnabled(enabled and not self._list_all_loading)
        self.table.setEnabled(enabled)

    def set_blocked_keys(self, keys: set[str]) -> None:
        changed = False
        self._blocked_keys = set(keys)
        remaining: list[str] = []
        for key in self._selected_keys:
            if key in self._blocked_keys:
                changed = True
                continue
            remaining.append(key)
        self._selected_keys = remaining
        self._refresh_table()
        if changed:
            self.selection_changed.emit()

    def clear(self) -> None:
        self._hits.clear()
        self._selected_keys.clear()
        self._blocked_keys.clear()
        self.search_box.clear()
        self.table.setRowCount(0)
        self.selected_summary.setText("0 distribution lists selected")
        self.status.setText("Search for a distribution list or choose Show all.")
        self._list_all_loading = False

    def selected_groups(
        self, known: list[DistributionListGroup]
    ) -> tuple[DistributionListGroup, ...]:
        by_key = {group_selection_key(group): group for group in known}
        return tuple(by_key[key] for key in self._selected_keys if key in by_key)

    def _group_key(self, group) -> str:
        object_id = getattr(group, "external_directory_object_id", None)
        if object_id:
            return object_id.casefold()
        identity = getattr(group, "exchange_identity", None) or getattr(
            group, "identity", ""
        )
        return str(identity).casefold()

    def _run_search(self) -> None:
        query = self.search_box.text().strip()
        if len(query) < LIVE_DISTRIBUTION_GROUP_SEARCH_MIN_CHARS:
            self._hits = []
            self._refresh_table()
            self.status.setText("Search for a distribution list or choose Show all.")
            return
        if self._search is None:
            self.status.setText("Exchange search is not available.")
            return
        try:
            self._search.search_groups(query)
            self.status.setText("Searching…")
        except ValueError as error:
            self.status.setText(str(error))

    def _on_show_all(self) -> None:
        if self._search is None:
            self.status.setText("Exchange search is not available.")
            return
        self._list_all_loading = True
        self.show_all_button.setEnabled(False)
        self.status.setText("Loading distribution lists…")
        try:
            self._search.load_all_groups()
        except ValueError as error:
            self._list_all_loading = False
            self.show_all_button.setEnabled(True)
            self.status.setText(str(error))

    def _on_search_completed(self, payload: object) -> None:
        if not isinstance(payload, ExchangeDistributionGroupSearchPayload):
            return
        if payload.list_all:
            self._list_all_loading = False
            self.show_all_button.setEnabled(self.search_box.isEnabled())
        self._hits = list(payload.candidates)
        exact = "@" in payload.query
        dynamic_only = (
            not payload.list_all
            and exact
            and self._hits
            and all(hit.is_dynamic for hit in self._hits)
        )
        self._refresh_table()
        if payload.list_all:
            if not self._hits:
                self.status.setText("No distribution lists found.")
            else:
                self.status.setText(f"{len(self._hits)} distribution lists loaded.")
        elif dynamic_only:
            self.status.setText(DYNAMIC_GROUP_UNSUPPORTED)
        elif not self._hits:
            self.status.setText("No matching distribution lists.")
        else:
            self.status.setText(f"{len(self._hits)} result(s).")

    def _on_search_failed(self, message: str) -> None:
        self._list_all_loading = False
        self.show_all_button.setEnabled(self.search_box.isEnabled())
        self.status.setText(message)

    def _refresh_table(self) -> None:
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for row, hit in enumerate(self._hits):
            self.table.insertRow(row)
            key = self._group_key(hit)
            blocked = key in self._blocked_keys
            selectable = not hit.is_dynamic and not blocked
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsEnabled
            if selectable:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            check.setFlags(flags)
            checked = selectable and key in self._selected_keys
            check.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            check.setData(Qt.ItemDataRole.UserRole, key)
            if blocked:
                check.setToolTip(
                    "This distribution list is already selected in the other list."
                )
            self.table.setItem(row, 0, check)
            name = QTableWidgetItem(hit.display_name)
            kind = QTableWidgetItem(group_type_label(hit.recipient_type_details))
            smtp = QTableWidgetItem(hit.primary_smtp_address or "")
            if hit.is_dynamic:
                name.setToolTip(DYNAMIC_GROUP_UNSUPPORTED)
            self.table.setItem(row, 1, name)
            self.table.setItem(row, 2, kind)
            self.table.setItem(row, 3, smtp)
            if not hit.is_dynamic and self._remember is not None:
                self._remember(hit)
        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)
        self._update_summary()

    def _selection_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if not key:
            return
        if key in self._blocked_keys:
            self.table.blockSignals(True)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.table.blockSignals(False)
            return
        if item.checkState() is Qt.CheckState.Checked:
            if key not in self._selected_keys:
                self._selected_keys.append(key)
        elif key in self._selected_keys:
            self._selected_keys.remove(key)
        self._update_summary()
        self.selection_changed.emit()

    def _update_summary(self) -> None:
        count = len(self._selected_keys)
        noun = "distribution list" if count == 1 else "distribution lists"
        self.selected_summary.setText(f"{count} {noun} selected")


def _format_names(names: tuple[str, ...]) -> str:
    labels = [name for name in names if name]
    if not labels:
        return ""
    if len(labels) <= 3:
        return " · ".join(labels)
    extra = len(labels) - 3
    return f"{labels[0]} · {labels[1]} · {labels[2]} · +{extra} more"


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _group_plan_targets(
    targets: tuple[ActionPlanTarget, ...],
) -> OrderedDict[str, OrderedDict[str, list[ActionPlanTarget]]]:
    grouped: OrderedDict[str, OrderedDict[str, list[ActionPlanTarget]]] = OrderedDict()
    for item in targets:
        group = item.target.display_name or item.target.exchange_mailbox_identity or "—"
        user = item.target.exchange_delegate_display_name or (
            item.target.user_principal_name or "—"
        )
        grouped.setdefault(group, OrderedDict()).setdefault(user, []).append(item)
    return grouped


def _group_results(
    results: tuple[ActionTargetResult, ...],
) -> OrderedDict[str, OrderedDict[str, list[ActionTargetResult]]]:
    grouped: OrderedDict[str, OrderedDict[str, list[ActionTargetResult]]] = OrderedDict()
    for item in results:
        group = item.target.display_name or item.target.exchange_mailbox_identity or "—"
        user = item.target.exchange_delegate_display_name or (
            item.target.user_principal_name or "—"
        )
        grouped.setdefault(group, OrderedDict()).setdefault(user, []).append(item)
    return grouped


def _result_mark(result: ActionTargetResult) -> str:
    if result.verification is VerificationState.VERIFIED_SUCCESS:
        return "✓"
    if result.outcome is TargetOutcome.NO_CHANGE:
        return "–"
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "…"
    if result.outcome is TargetOutcome.FAILED:
        return "✕"
    if result.outcome is TargetOutcome.UNCERTAIN:
        return "?"
    if result.outcome is TargetOutcome.SKIPPED:
        return "–"
    if result.outcome is TargetOutcome.BLOCKED:
        return "✕"
    if result.outcome is TargetOutcome.SUCCEEDED:
        return "…"
    return "✕"


def _is_remove_result(result: ActionTargetResult) -> bool:
    text = f"{result.requested_change or ''} {result.step_label or ''}"
    return "remove" in text.casefold()


def _result_state_label(result: ActionTargetResult) -> str:
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "Not verified"
    if result.outcome is TargetOutcome.NO_CHANGE:
        return result.requested_change or result.step_label or ALREADY_MEMBER_LABEL
    if result.verification is VerificationState.VERIFICATION_FAILED:
        return "Not verified"
    if result.outcome is TargetOutcome.SUCCEEDED:
        return "Removed" if _is_remove_result(result) else "Added"
    if result.outcome is TargetOutcome.FAILED:
        return "Failed"
    if result.outcome is TargetOutcome.UNCERTAIN:
        return "Uncertain"
    if result.outcome is TargetOutcome.SKIPPED:
        return "Skipped"
    if result.outcome is TargetOutcome.BLOCKED:
        return "Blocked"
    return result.outcome.value


def _verification_short(result: ActionTargetResult) -> str:
    if result.outcome is TargetOutcome.NO_CHANGE:
        return ""
    if result.verification is VerificationState.VERIFIED_SUCCESS:
        return "Verified in Exchange"
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "Not verified"
    if result.verification is VerificationState.VERIFICATION_FAILED:
        return "Not verified"
    if result.verification is VerificationState.UNCERTAIN:
        return "Uncertain"
    return ""


class DistributionListMembershipStudio(QDialog):
    """Window-modal membership add/remove workflow."""

    review_requested = pyqtSignal(object)
    execute_requested = pyqtSignal()
    close_to_exchange = pyqtSignal()
    workflow_closed = pyqtSignal()
    exchange_connect_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Distribution List Membership")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumSize(1100, 760)
        self.resize(1100, 760)

        self._exchange: ExchangeSessionService | None = None
        self._graph: GraphSessionService | None = None
        self._tenant_id: str | None = None
        self._graph_tenant_id: str | None = None
        self._exchange_connected = False
        self._exchange_epoch: int | None = None
        self._plan: ActionPlan | None = None
        self._preflight: ActionPreflight | None = None
        self._scope: DistributionListMembershipScope | None = None
        self._execution: ActionExecutionResult | None = None
        self._executing = False
        self._preparing = False
        self._invalidated = False
        self._saved_size = None
        self._operation_id: str | None = None
        self._groups: list[DistributionListGroup] = []
        self._resources_exchange_executable = True
        self._exchange_connecting = False
        self._exchange_graph_signed_in = False
        self._exchange_connection_status_line = "Exchange Online is not connected."
        self._syncing_exclusion = False

        title = QLabel("Distribution List Membership")
        title.setObjectName("PageTitle")
        self._title = title
        subtitle = QLabel("Add or remove users on Exchange distribution lists.")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        self._subtitle = subtitle
        self._banner = QLabel("")
        self._banner.setObjectName("Muted")
        self._banner.setWordWrap(True)
        self._banner.hide()
        self._step_indicator = _MembershipStepIndicator()
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_groups_page())
        self._stack.addWidget(self._build_users_page())
        self._stack.addWidget(self._build_review_page())
        self._stack.addWidget(self._build_results_page())
        self._stack.currentChanged.connect(self._on_page_changed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self._banner)
        layout.addWidget(self._step_indicator)
        layout.addWidget(self._stack, 1)
        self.show_groups_page()

    @property
    def workflow_page(self) -> int:
        return self._stack.currentIndex()

    def is_executing(self) -> bool:
        return self._executing or self._preparing

    def is_preparing(self) -> bool:
        return self._preparing

    @property
    def operation_id(self) -> str | None:
        return self._operation_id

    def set_operation_id(self, operation_id: str | None) -> None:
        self._operation_id = operation_id

    def owns_operation(self, operation_id: str | None) -> bool:
        if not operation_id or not self._operation_id:
            return False
        return self._operation_id == operation_id

    def clear_operation_ownership(self) -> None:
        self._operation_id = None

    def bind_services(
        self,
        graph: GraphSessionService,
        exchange: ExchangeSessionService,
        user_resolver,
        user_search: ExchangeDelegateSearchController,
    ) -> None:
        self._graph = graph
        self._exchange = exchange
        self._user_selector.bind_services(user_search, user_resolver)

    def bind_group_search(
        self,
        add_search: ExchangeDistributionGroupSearchController,
        remove_search: ExchangeDistributionGroupSearchController | None = None,
    ) -> None:
        self._add_panel.bind_search(add_search, self._remember_group)
        self._remove_panel.bind_search(
            remove_search or add_search, self._remember_group
        )

    def set_graph_policy(
        self,
        *,
        connected: bool,
        users_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        previous_tenant = self._graph_tenant_id
        self._graph_tenant_id = tenant_id
        self._user_selector.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=graph_generation,
            tenant_id=tenant_id,
        )
        tenant_changed = (
            tenant_id
            and previous_tenant
            and tenant_id.casefold() != previous_tenant.casefold()
        )
        if tenant_changed:
            self.invalidate("Tenant changed. Distribution list selections were cleared.")

    def set_exchange_policy(
        self,
        *,
        connected: bool,
        tenant_id: str | None,
        exchange_epoch: int,
    ) -> None:
        previous_tenant = self._tenant_id
        previous_epoch = self._exchange_epoch
        self._exchange_connected = connected
        if tenant_id:
            self._tenant_id = tenant_id
        self._exchange_epoch = exchange_epoch
        self._user_selector.set_exchange_policy(
            connected=connected,
            tenant_id=tenant_id,
            exchange_epoch=exchange_epoch,
        )
        tenant_changed = (
            tenant_id
            and previous_tenant
            and tenant_id.casefold() != previous_tenant.casefold()
        )
        epoch_changed = previous_epoch is not None and previous_epoch != exchange_epoch
        if not connected:
            self.invalidate("Exchange Online disconnected. The workflow was reset.")
            self._refresh_exchange_connection_display()
            return
        if tenant_changed or epoch_changed:
            self.invalidate(
                "Exchange session changed. Distribution list selections were cleared."
            )
            return
        self._refresh_resource_discovery_controls()
        self._refresh_exchange_connection_display()

    def set_exchange_executable(self, executable: bool) -> None:
        self._resources_exchange_executable = executable
        self._refresh_resource_discovery_controls()
        self._refresh_exchange_connection_display()

    def set_exchange_connecting(self, connecting: bool) -> None:
        self._exchange_connecting = connecting
        self._refresh_exchange_connection_display()
        self._refresh_resource_discovery_controls()

    def apply_exchange_connection_status(
        self,
        *,
        status_line: str,
        graph_signed_in: bool,
    ) -> None:
        self._exchange_connection_status_line = status_line
        self._exchange_graph_signed_in = graph_signed_in
        self._refresh_exchange_connection_display()

    def invalidate(self, message: str) -> None:
        self._invalidated = True
        self._plan = None
        self._preflight = None
        self._scope = None
        self._show_banner(message)
        if self.is_executing():
            self._apply.setEnabled(False)
            return
        self.reset_workflow()
        self._show_banner(message)

    def reset_workflow(self) -> None:
        if self.is_executing():
            return
        self._groups.clear()
        self._add_panel.clear()
        self._remove_panel.clear()
        self._user_selector.clear_all()
        self._plan = None
        self._preflight = None
        self._scope = None
        self._execution = None
        self._confirm.clear()
        self._review_browser.clear()
        self._results_browser.clear()
        self._apply.setEnabled(False)
        self.show_groups_page()
        self._update_groups_continue()
        self._on_user_selection_changed()

    def open_clean(self) -> None:
        if not self.is_executing():
            self._invalidated = False
            self._show_banner("")
            self.reset_workflow()
            self._refresh_exchange_connection_display()
            self._refresh_resource_discovery_controls()
        self.show()
        self.raise_()
        self.activateWindow()

    def finish_preparing(self) -> None:
        """Always clear the preparing lock after success, no-change, block, or error."""
        self._preparing = False
        self._lock_navigation(False)
        self._update_review_execute_state()

    def set_preparing(self, preparing: bool) -> None:
        self._preparing = preparing
        if preparing:
            self._review_status.setText("Preparing preview…")
            self._apply.setEnabled(False)
            self._lock_navigation(True)
        else:
            self.finish_preparing()

    def set_executing(self, executing: bool) -> None:
        self._executing = executing
        if executing:
            self._review_status.setText("Applying membership changes…")
            self._apply.setEnabled(False)
            self._apply.setText("Applying membership changes…")
            self._lock_navigation(True)
        else:
            self._lock_navigation(False)
            self._apply.setText("Apply membership changes")
            self._update_review_execute_state()

    def present_review(
        self,
        plan: ActionPlan | None,
        preflight: ActionPreflight | None,
        scope,
    ) -> None:
        self._plan = plan
        self._preflight = preflight
        self._scope = scope
        self.finish_preparing()
        self._render_review()
        self.show_review_page()

    def present_results(self, execution: ActionExecutionResult | None) -> None:
        self._execution = execution
        self._executing = False
        self.finish_preparing()
        self._lock_navigation(False)
        self._render_results()
        self.show_results_page()

    def show_prepare_error(self, message: str) -> None:
        self.finish_preparing()
        self._review_status.setText(message)
        self._show_banner(message)

    def confirmation_token_matches(self) -> bool:
        return self._confirm.text() == CONFIRMATION_TOKEN

    def show_groups_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_GROUPS)

    def show_users_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_USERS)
        self._update_users_header()
        self._update_users_footer()

    def show_review_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_REVIEW)

    def show_results_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_RESULTS)

    def _lock_navigation(self, locked: bool) -> None:
        enabled = not locked
        self._users_back.setEnabled(enabled)
        self._user_continue.setEnabled(
            enabled and self._user_selector.has_confirmed_delegates()
        )
        self._review_back.setEnabled(enabled)
        if not locked:
            self._update_groups_continue()
            self._update_review_execute_state()
        else:
            self._mailbox_continue.setEnabled(False)
            self._apply.setEnabled(False)
        self._refresh_resource_discovery_controls()

    def _resource_discovery_available(self) -> bool:
        if self._exchange_connecting:
            return False
        return self._resources_exchange_executable and self._exchange_connected

    def _refresh_resource_discovery_controls(self) -> None:
        busy = self.is_executing()
        executable = self._resource_discovery_available()
        self._resources_back.setEnabled(not busy)
        enabled = executable and not busy
        self._add_panel.set_controls_enabled(enabled)
        self._remove_panel.set_controls_enabled(enabled)
        self._update_groups_continue()

    def _refresh_exchange_connection_display(self) -> None:
        if self._exchange_connecting:
            self._exchange_connection_status.setText("Connecting…")
            self._exchange_connect_button.setText("Connecting…")
            self._exchange_connect_button.setEnabled(False)
            self._exchange_connect_button.show()
            return
        if self._resource_discovery_available():
            self._exchange_connection_status.setText(
                self._exchange_connection_status_line
            )
            self._exchange_connect_button.hide()
            return
        self._exchange_connection_status.setText(self._exchange_connection_status_line)
        self._exchange_connect_button.setText("Connect Exchange Online")
        self._exchange_connect_button.show()
        self._exchange_connect_button.setEnabled(
            self._exchange_graph_signed_in and not self.is_executing()
        )

    def _show_banner(self, message: str) -> None:
        if message:
            self._banner.setText(message)
            self._banner.show()
        else:
            self._banner.clear()
            self._banner.hide()

    def _build_groups_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Select distribution lists")
        heading.setObjectName("PageTitle")
        self._resource_heading = heading
        self._add_panel = _DlGroupPanel("Add membership to")
        self._remove_panel = _DlGroupPanel("Remove membership from")
        self._add_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._remove_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._group_search_box = self._add_panel.search_box
        self._group_show_all_button = self._add_panel.show_all_button
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self._add_panel)
        splitter.addWidget(self._remove_panel)
        splitter.setChildrenCollapsible(False)
        self._mailbox_continue = QPushButton("Continue →")
        self._mailbox_continue.setObjectName("PrimaryAction")
        self._mailbox_continue.setEnabled(False)
        self._mailbox_continue.clicked.connect(self._goto_users)
        self._resources_back = QPushButton("← Back to Exchange")
        self._resources_back.clicked.connect(self._back_to_exchange)
        self._exchange_connection_status = QLabel("Exchange Online is not connected.")
        self._exchange_connection_status.setObjectName("Muted")
        self._exchange_connection_status.setWordWrap(True)
        self._exchange_connect_button = QPushButton("Connect Exchange Online")
        self._exchange_connect_button.clicked.connect(
            lambda: self.exchange_connect_requested.emit()
        )
        self._group_status = QLabel("")
        self._group_status.setObjectName("Muted")
        self._group_status.setWordWrap(True)
        connection_row = QHBoxLayout()
        connection_row.addWidget(self._exchange_connection_status, 1)
        connection_row.addWidget(self._exchange_connect_button)
        footer = QHBoxLayout()
        footer.addWidget(self._resources_back)
        footer.addWidget(self._group_status, 1)
        footer.addWidget(self._mailbox_continue)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addLayout(connection_row)
        layout.addWidget(splitter, 1)
        layout.addLayout(footer)
        return page

    def _build_users_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Select users")
        heading.setObjectName("PageTitle")
        self._users_heading = heading
        self._users_group_count = QLabel("")
        self._users_group_count.setObjectName("Muted")
        self._users_group_names = QLabel("")
        self._users_group_names.setObjectName("Muted")
        self._users_group_names.setWordWrap(True)
        self._user_selector = ExchangeDelegateSelectorWidget()
        self._users_back = QPushButton("← Distribution lists")
        self._users_back.clicked.connect(self.show_groups_page)
        self._users_footer_summary = QLabel("")
        self._users_footer_summary.setObjectName("Muted")
        self._user_continue = QPushButton("Review →")
        self._user_continue.setObjectName("PrimaryAction")
        self._user_continue.setEnabled(False)
        self._user_continue.clicked.connect(self._emit_review)
        self._user_selector.selection_changed.connect(self._on_user_selection_changed)
        footer = QHBoxLayout()
        footer.addWidget(self._users_back)
        footer.addWidget(self._users_footer_summary, 1)
        footer.addWidget(self._user_continue)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(self._users_group_count)
        layout.addWidget(self._users_group_names)
        layout.addWidget(self._user_selector, 1)
        layout.addLayout(footer)
        return page

    def _build_review_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Review membership changes")
        heading.setObjectName("PageTitle")
        self._review_heading = heading
        self._review_counts = QLabel("")
        self._review_counts.setObjectName("Muted")
        self._review_meta = QLabel("")
        self._review_meta.setObjectName("Muted")
        self._review_meta.setWordWrap(True)
        self._review_blocked = QLabel("")
        self._review_blocked.setWordWrap(True)
        self._review_browser = QTextBrowser()
        self._review_browser.setOpenExternalLinks(False)
        self._review_status = QLabel("")
        self._review_status.setObjectName("Muted")
        self._review_status.setWordWrap(True)
        self._confirm_help = QLabel(f"Type {CONFIRMATION_TOKEN} to confirm:")
        self._confirm = QLineEdit()
        self._confirm.setPlaceholderText(CONFIRMATION_TOKEN)
        self._confirm.textChanged.connect(self._update_review_execute_state)
        self._details_toggle = QPushButton("Technical details")
        self._details_toggle.setCheckable(True)
        self._details_toggle.setFlat(True)
        self._details_toggle.toggled.connect(self._render_review)
        self._review_back = QPushButton("← Users")
        self._review_back.clicked.connect(self.show_users_page)
        self._apply = QPushButton("Apply membership changes")
        self._apply.setObjectName("PrimaryAction")
        self._apply.setEnabled(False)
        self._apply.clicked.connect(self._emit_execute)
        footer = QHBoxLayout()
        footer.addWidget(self._review_back)
        footer.addWidget(self._review_status, 1)
        footer.addWidget(self._apply)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(self._review_counts)
        layout.addWidget(self._review_meta)
        layout.addWidget(self._review_blocked)
        layout.addWidget(self._review_browser, 1)
        layout.addWidget(self._details_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._confirm_help)
        layout.addWidget(self._confirm)
        layout.addLayout(footer)
        return page

    def _build_results_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Completed")
        heading.setObjectName("PageTitle")
        self._results_summary = QLabel("")
        self._results_summary.setWordWrap(True)
        self._results_overall = QLabel("")
        self._results_overall.setObjectName("PageTitle")
        self._results_browser = QTextBrowser()
        self._results_details_toggle = QPushButton("Technical details")
        self._results_details_toggle.setCheckable(True)
        self._results_details_toggle.setFlat(True)
        self._results_details_toggle.toggled.connect(self._render_results)
        copy_btn = QPushButton("Copy results")
        copy_btn.clicked.connect(self._copy_results)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        back_exchange = QPushButton("Back to Exchange")
        back_exchange.clicked.connect(self._back_to_exchange)
        footer = QHBoxLayout()
        footer.addWidget(copy_btn)
        footer.addStretch()
        footer.addWidget(close_btn)
        footer.addWidget(back_exchange)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(self._results_overall)
        layout.addWidget(self._results_summary)
        layout.addWidget(self._results_browser, 1)
        layout.addWidget(self._results_details_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(footer)
        return page

    def _on_page_changed(self, index: int) -> None:
        self._step_indicator.set_active(index)
        if index != STUDIO_PAGE_USERS:
            self._user_selector.on_page_hidden()
        if index == STUDIO_PAGE_USERS:
            self._update_users_header()
            self._update_users_footer()

    def _on_user_selection_changed(self) -> None:
        self._user_continue.setEnabled(
            self._user_selector.has_confirmed_delegates() and not self.is_executing()
        )
        self._update_users_footer()

    def _sync_mutual_exclusion(self) -> None:
        if self._syncing_exclusion:
            return
        self._syncing_exclusion = True
        try:
            self._add_panel.set_blocked_keys(set(self._remove_panel.selected_keys))
            self._remove_panel.set_blocked_keys(set(self._add_panel.selected_keys))
        finally:
            self._syncing_exclusion = False
        self._update_groups_continue()

    def _update_groups_continue(self) -> None:
        self._mailbox_continue.setEnabled(
            bool(self._selected_add_groups() or self._selected_remove_groups())
            and not self.is_executing()
        )

    def _update_users_header(self) -> None:
        add_groups = self._selected_add_groups()
        remove_groups = self._selected_remove_groups()
        add_count = len(add_groups)
        remove_count = len(remove_groups)
        self._users_group_count.setText(
            f"Add membership to: {add_count}    Remove membership from: {remove_count}"
        )
        names = _format_names(
            tuple(item.display_name for item in (*add_groups, *remove_groups))
        )
        self._users_group_names.setText(names)

    def _update_users_footer(self) -> None:
        add_count = len(self._selected_add_groups())
        remove_count = len(self._selected_remove_groups())
        user_count = len(self._user_selector.build_target_identities())
        user_noun = "user" if user_count == 1 else "users"
        self._users_footer_summary.setText(
            f"Add: {add_count} · Remove: {remove_count} · {user_count} {user_noun}"
        )

    def _selected_add_groups(self) -> tuple[DistributionListGroup, ...]:
        return self._add_panel.selected_groups(self._groups)

    def _selected_remove_groups(self) -> tuple[DistributionListGroup, ...]:
        return self._remove_panel.selected_groups(self._groups)

    def _remember_group(self, hit: ExchangeDistributionGroupSearchResult) -> None:
        group = DistributionListGroup(
            exchange_identity=hit.exchange_identity,
            display_name=hit.display_name,
            alias=hit.alias,
            primary_smtp_address=hit.primary_smtp_address,
            external_directory_object_id=hit.external_directory_object_id,
            recipient_type_details=str(hit.recipient_type_details or ""),
            is_dir_synced=bool(hit.is_dir_synced),
        )
        key = group_selection_key(group)
        for index, existing in enumerate(self._groups):
            if group_selection_key(existing) == key:
                self._groups[index] = group
                return
        self._groups.append(group)

    def _goto_users(self) -> None:
        if not self._selected_add_groups() and not self._selected_remove_groups():
            self._group_status.setText("Select at least one distribution list.")
            return
        self._group_status.clear()
        self.show_users_page()

    def _emit_review(self) -> None:
        if not self._user_selector.has_confirmed_delegates():
            return
        identities = self._user_selector.build_target_identities()
        if not identities:
            return
        add_groups = self._selected_add_groups()
        remove_groups = self._selected_remove_groups()
        if not add_groups and not remove_groups:
            return
        self._invalidated = False
        self._show_banner("")
        self.review_requested.emit(
            DistributionListMembershipReviewRequest(
                add_groups=add_groups,
                remove_groups=remove_groups,
                user_identities=identities,
            )
        )

    def _emit_execute(self) -> None:
        if self._invalidated or not self.confirmation_token_matches():
            return
        if self._plan is None or self._scope is None:
            return
        if not self._scope.mutations:
            return
        self.execute_requested.emit()

    def _has_mutations(self) -> bool:
        if self._scope is not None:
            return bool(self._scope.mutations)
        if self._plan is None:
            return False
        return any(
            item.eligibility is TargetEligibility.ELIGIBLE for item in self._plan.targets
        )

    def _update_review_execute_state(self) -> None:
        ready = bool(
            self._plan is not None
            and self._scope is not None
            and not self._invalidated
            and not self.is_executing()
            and self._has_mutations()
        )
        self._apply.setEnabled(ready and self.confirmation_token_matches())

    def _render_review(self) -> None:
        plan = self._plan
        scope = self._scope
        preflight = self._preflight
        if plan is None or scope is None:
            self._review_browser.setHtml("<p>No review is ready.</p>")
            self._review_counts.setText("")
            self._review_meta.setText("")
            self._apply.setEnabled(False)
            return
        add_mutations = sum(
            1
            for item in scope.mutations
            if item.change_kind is DistributionListMembershipChangeKind.ADD
        )
        remove_mutations = sum(
            1
            for item in scope.mutations
            if item.change_kind is DistributionListMembershipChangeKind.REMOVE
        )
        user_ids = {t.user.object_id.casefold() for t in scope.targets}
        self._review_counts.setText(
            f"Add lists: {len(scope.add_groups)}    Remove lists: {len(scope.remove_groups)}    "
            f"Users: {len(user_ids)}    Adds: {add_mutations}    Removes: {remove_mutations}"
        )
        operator = plan.operator.user_principal_name or plan.operator.display_name
        self._review_meta.setText(
            f"Exchange tenant: {plan.tenant_id}    Operator: {operator}"
        )
        satisfied = satisfied_state_message(scope)
        if satisfied:
            self._review_blocked.setText(satisfied)
        elif preflight and preflight.blocked_reason:
            self._review_blocked.setText(f"Blocked: {preflight.blocked_reason}")
        else:
            self._review_blocked.clear()
        add_ids = {g.exchange_identity.casefold() for g in scope.add_groups}
        remove_ids = {g.exchange_identity.casefold() for g in scope.remove_groups}
        html = ["<div>"]
        if scope.add_groups:
            html.append("<h2>Add membership to</h2>")
            html.extend(
                self._review_group_html(
                    tuple(
                        item
                        for item in plan.targets
                        if (item.target.exchange_mailbox_identity or "").casefold()
                        in add_ids
                    )
                )
            )
        if scope.remove_groups:
            html.append("<h2>Remove membership from</h2>")
            html.extend(
                self._review_group_html(
                    tuple(
                        item
                        for item in plan.targets
                        if (item.target.exchange_mailbox_identity or "").casefold()
                        in remove_ids
                    )
                )
            )
        if self._details_toggle.isChecked():
            html.append("<hr><p><b>Technical details</b></p>")
            html.append(f"<p>Operation ID: {_escape(plan.operation_id)}</p>")
        html.append("</div>")
        self._review_browser.setHtml("".join(html))
        self._update_review_execute_state()

    def _review_group_html(self, targets: tuple[ActionPlanTarget, ...]) -> list[str]:
        html: list[str] = []
        grouped = _group_plan_targets(targets)
        for group_name, users in grouped.items():
            html.append(f"<h3>{_escape(group_name)}</h3>")
            html.append("<ul>")
            for user_name, rows in users.items():
                for item in rows:
                    planned = item.planned_change
                    if item.eligibility is TargetEligibility.NO_CHANGE:
                        label = planned or ALREADY_MEMBER_LABEL
                        html.append(
                            f"<li style='opacity:0.55'>{_escape(user_name)} — "
                            f"{_escape(label)}</li>"
                        )
                    elif item.block_reason:
                        html.append(
                            f"<li>{_escape(user_name)} — <b>Blocked</b><br>"
                            f"{_escape(item.block_reason)}</li>"
                        )
                    else:
                        html.append(
                            f"<li>{_escape(user_name)} — "
                            f"<b>{_escape(planned or ADD_MEMBER_LABEL)}</b></li>"
                        )
            html.append("</ul>")
        return html

    def _render_results(self) -> None:
        execution = self._execution
        if execution is None:
            self._results_browser.setHtml("<p>No results yet.</p>")
            return
        added = 0
        removed = 0
        no_change = 0
        failed = 0
        uncertain = 0
        for item in execution.target_results:
            if item.outcome is TargetOutcome.NO_CHANGE:
                no_change += 1
            elif (
                item.outcome is TargetOutcome.SUCCEEDED
                and item.verification is VerificationState.VERIFIED_SUCCESS
            ):
                if _is_remove_result(item):
                    removed += 1
                else:
                    added += 1
            elif item.outcome is TargetOutcome.FAILED:
                failed += 1
            elif item.outcome is TargetOutcome.UNCERTAIN:
                uncertain += 1
        self._results_summary.setText(
            f"Added: {added}    Removed: {removed}    No change: {no_change}    "
            f"Failed: {failed}    Uncertain: {uncertain}"
        )
        overall = {
            ActionStatus.SUCCEEDED: "Succeeded",
            ActionStatus.PARTIAL: "Partial",
            ActionStatus.FAILED: "Failed",
            ActionStatus.UNCERTAIN: "Uncertain",
        }.get(execution.status, execution.status.value)
        self._results_overall.setText(overall)
        html = ["<div>"]
        grouped = _group_results(execution.target_results)
        for group_name, users in grouped.items():
            html.append(f"<h3>{_escape(group_name)}</h3>")
            for user_name, rows in users.items():
                for item in rows:
                    mark = _result_mark(item)
                    state_line = _escape(_result_state_label(item))
                    verify_line = _verification_short(item)
                    html.append(f"<p>{mark} <b>{_escape(user_name)}</b><br>{state_line}")
                    if verify_line:
                        html.append(f"<br>{_escape(verify_line)}")
                    html.append("</p>")
                    if item.safe_error:
                        html.append(
                            "<p style='white-space:pre-wrap; margin-left:12px'>"
                            f"{_escape(item.safe_error)}</p>"
                        )
                    if self._results_details_toggle.isChecked():
                        html.append(
                            "<p style='opacity:0.75; margin-left:12px'>"
                            f"Outcome: {_escape(item.outcome.value)}<br>"
                            f"Verification: {_escape(item.verification.value)}<br>"
                            f"Operation ID: {_escape(execution.operation_id)}</p>"
                        )
        html.append(
            f"<p style='opacity:0.75; margin-top:16px'>{_escape(EAC_MEMBERS_NOTE)}</p>"
        )
        html.append("</div>")
        self._results_browser.setHtml("".join(html))

    def _copy_results(self) -> None:
        QGuiApplication.clipboard().setText(self._results_browser.toPlainText())

    def _back_to_exchange(self) -> None:
        self.close()
        self.close_to_exchange.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and not self.is_executing():
            self._back_to_exchange()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._executing:
            event.ignore()
            self._review_status.setText(
                "Membership changes are still being applied. The window will stay open."
            )
            return
        if self._preparing:
            self.finish_preparing()
        self._saved_size = self.size()
        super().closeEvent(event)
        if event.isAccepted():
            self.workflow_closed.emit()

    def showEvent(self, event) -> None:  # noqa: N802
        if self._saved_size is not None:
            self.resize(self._saved_size)
        super().showEvent(event)
