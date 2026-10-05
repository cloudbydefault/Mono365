"""Exchange Permission Studio — dedicated workflow window around the safe engine."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QKeyEvent
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.distribution_group_delegation import (
    DYNAMIC_GROUP_UNSUPPORTED,
    DistributionGroupDelegationGroup,
    DistributionGroupDelegationScope,
)
from mono365.actions.shared_mailbox_delegation import (
    AUTOMAP_HELP,
    CONFIRMATION_TOKEN,
    ExchangeDelegationResourceKind,
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegationMailbox,
    SharedMailboxDelegationScope,
    SharedMailboxPermissionChange,
    operation_label,
    permission_label,
)
from mono365.actions.shared_mailbox_delegation_prepare import load_shared_mailbox_inventory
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
from mono365.ui.views.shared_mailbox_permissions import SharedMailboxReviewRequest

STUDIO_PAGE_RESOURCES = 0
STUDIO_PAGE_DELEGATES = 1
STUDIO_PAGE_PERMISSIONS = 2
STUDIO_PAGE_REVIEW = 3
STUDIO_PAGE_RESULTS = 4


@dataclass(frozen=True, slots=True)
class DistributionListReviewRequest:
    groups: tuple[DistributionGroupDelegationGroup, ...]
    delegate_identities: tuple
    send_as: SharedMailboxPermissionChange
    send_on_behalf: SharedMailboxPermissionChange
    add_delegates_as_members: bool = True

def _permission_kind(value: str | None) -> ExchangePermissionKind:
    try:
        return ExchangePermissionKind(value or ExchangePermissionKind.FULL_ACCESS.value)
    except ValueError:
        return ExchangePermissionKind.FULL_ACCESS


def _result_kind_label(result: ActionTargetResult) -> str:
    kind = _permission_kind(result.target.exchange_permission_kind)
    if kind is ExchangePermissionKind.GROUP_MEMBERSHIP:
        return "Group membership"
    return permission_label(kind)


_NO_CHANGE_PLANNED = frozenset(
    {"No change", "Already granted", "Already absent", "Already a member"}
)


class _StudioStepIndicator(QWidget):
    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: list[QLabel] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(20)
        for text in (
            "1 · Mailboxes",
            "2 · Delegates",
            "3 · Permissions",
            "4 · Review",
            "5 · Results",
        ):
            label = QLabel(text)
            self._labels.append(label)
            row.addWidget(label)
        row.addStretch()
        self.set_active(STUDIO_PAGE_RESOURCES)

    def set_resource_label(self, text: str) -> None:
        self._labels[0].setText(text)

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


def _format_names(names: tuple[str, ...]) -> str:
    labels = [name for name in names if name]
    if not labels:
        return ""
    if len(labels) <= 3:
        return " · ".join(labels)
    extra = len(labels) - 3
    return f"{labels[0]} · {labels[1]} · {labels[2]} · +{extra} more"


def _planned_verb(planned: str) -> str:
    if planned == "Grant":
        return "Add"
    return planned


def _result_kind_label_from_plan(item: ActionPlanTarget) -> str:
    kind = _permission_kind(item.target.exchange_permission_kind)
    if kind is ExchangePermissionKind.GROUP_MEMBERSHIP:
        return "Group membership"
    return permission_label(kind)


def _sort_exchange_result_rows(
    rows: list,
) -> list:
    order = {
        ExchangePermissionKind.GROUP_MEMBERSHIP.value: 0,
        ExchangePermissionKind.SEND_AS.value: 1,
        ExchangePermissionKind.SEND_ON_BEHALF.value: 2,
    }
    return sorted(
        rows,
        key=lambda item: order.get(item.target.exchange_permission_kind or "", 99),
    )


def _group_plan_targets(
    targets: tuple[ActionPlanTarget, ...],
) -> OrderedDict[str, OrderedDict[str, list[ActionPlanTarget]]]:
    grouped: OrderedDict[str, OrderedDict[str, list[ActionPlanTarget]]] = OrderedDict()
    for item in targets:
        mailbox = item.target.display_name or item.target.exchange_mailbox_identity or "—"
        delegate = item.target.exchange_delegate_display_name or (
            item.target.user_principal_name or "—"
        )
        grouped.setdefault(mailbox, OrderedDict()).setdefault(delegate, []).append(item)
    return grouped


def _group_results(
    results: tuple[ActionTargetResult, ...],
) -> OrderedDict[str, OrderedDict[str, list[ActionTargetResult]]]:
    grouped: OrderedDict[str, OrderedDict[str, list[ActionTargetResult]]] = OrderedDict()
    for item in results:
        mailbox = item.target.display_name or item.target.exchange_mailbox_identity or "—"
        delegate = item.target.exchange_delegate_display_name or (
            item.target.user_principal_name or "—"
        )
        grouped.setdefault(mailbox, OrderedDict()).setdefault(delegate, []).append(item)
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
    if result.outcome is TargetOutcome.SUCCEEDED:
        return "…"
    return "✕"


def _result_state_label(result: ActionTargetResult) -> str:
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "Not verified"
    if result.outcome is TargetOutcome.NO_CHANGE:
        if result.requested_change == "Already a member":
            return "Already a member"
        return "No change"
    if result.outcome is TargetOutcome.SUCCEEDED:
        change = result.requested_change or ""
        if change.startswith("Grant"):
            return "Added"
        if change.startswith("Remove"):
            return "Removed"
        return change or "Succeeded"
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
        return "Delayed"
    if result.verification is VerificationState.VERIFICATION_FAILED:
        return "Verification failed"
    if result.verification is VerificationState.UNCERTAIN:
        return "Uncertain"
    if result.outcome is TargetOutcome.SKIPPED:
        return "Skipped"
    return result.verification.value.replace("_", " ").title()


class ExchangePermissionStudio(QDialog):
    """Window-modal Exchange permission workflow. Review/execute stay in this window."""

    review_requested = pyqtSignal(object)
    execute_requested = pyqtSignal()
    close_to_exchange = pyqtSignal()
    workflow_closed = pyqtSignal()
    exchange_connect_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Exchange Permission Studio")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumSize(1100, 760)
        self.resize(1100, 760)
        self.resource_kind = ExchangeDelegationResourceKind.SHARED_MAILBOX

        self._exchange: ExchangeSessionService | None = None
        self._graph: GraphSessionService | None = None
        self._tenant_id: str | None = None
        self._graph_tenant_id: str | None = None
        self._exchange_connected = False
        self._exchange_epoch: int | None = None
        self._mailboxes: list[SharedMailboxDelegationMailbox] = []
        self._selected_mailbox_keys: list[str] = []
        self._plan: ActionPlan | None = None
        self._preflight: ActionPreflight | None = None
        self._scope: SharedMailboxDelegationScope | None = None
        self._execution: ActionExecutionResult | None = None
        self._executing = False
        self._preparing = False
        self._invalidated = False
        self._invalidate_message = ""
        self._saved_size = None
        self._operation_id: str | None = None
        self._groups: list[DistributionGroupDelegationGroup] = []
        self._selected_group_keys: list[str] = []
        self._group_search_hits: list[ExchangeDistributionGroupSearchResult] = []
        self._group_search: ExchangeDistributionGroupSearchController | None = None
        self._group_list_all_loading = False
        self._resources_exchange_executable = True
        self._exchange_connecting = False
        self._exchange_graph_signed_in = False
        self._exchange_connection_status_line = "Exchange Online is not connected."
        self._group_search_timer = QTimer(self)
        self._group_search_timer.setSingleShot(True)
        self._group_search_timer.setInterval(LIVE_DISTRIBUTION_GROUP_SEARCH_DEBOUNCE_MS)
        self._group_search_timer.timeout.connect(self._run_group_search)

        title = QLabel("Exchange Permission Studio")
        title.setObjectName("PageTitle")
        self._title = title
        subtitle = QLabel(
            "Shared mailbox permissions. Prepare, confirm, and apply through the "
            "existing Exchange safety engine."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        self._subtitle = subtitle
        self._banner = QLabel("")
        self._banner.setObjectName("Muted")
        self._banner.setWordWrap(True)
        self._banner.hide()
        self._step_indicator = _StudioStepIndicator()
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_mailbox_page())
        self._stack.addWidget(self._build_delegate_page())
        self._stack.addWidget(self._build_permission_page())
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
        self.show_resources_page()

    @property
    def workflow_page(self) -> int:
        return self._stack.currentIndex()

    def is_executing(self) -> bool:
        return self._executing or self._preparing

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
        delegate_search: ExchangeDelegateSearchController,
    ) -> None:
        self._graph = graph
        self._exchange = exchange
        self._delegate_selector.bind_services(delegate_search, user_resolver)

    def bind_group_search(
        self, group_search: ExchangeDistributionGroupSearchController
    ) -> None:
        self._group_search = group_search
        group_search.search_completed.connect(self._on_group_search_completed)
        group_search.search_failed.connect(self._on_group_search_failed)

    def configure(self, resource_kind: ExchangeDelegationResourceKind) -> None:
        # DISTRIBUTION_LIST mode is dormant as of v0.23. The hub opens
        # DistributionListMembershipStudio instead. Keep this path for tests of
        # the unused v0.22 permission UI.
        self.resource_kind = resource_kind
        self._apply_resource_mode()

    def _is_distribution_list_mode(self) -> bool:
        return self.resource_kind is ExchangeDelegationResourceKind.DISTRIBUTION_LIST

    def _apply_resource_mode(self) -> None:
        dl = self._is_distribution_list_mode()
        if dl:
            self.setWindowTitle("Distribution List permissions")
            self._subtitle.setText(
                "Distribution List permissions. Prepare, confirm, and apply Send As "
                "and Send on Behalf through the existing Exchange safety engine."
            )
            self._step_indicator.set_resource_label("1 · Groups")
            self._resource_heading.setText("Select distribution lists")
            self._delegates_back.setText("← Groups")
            self._review_heading.setText("Distribution List permissions")
            self._mailbox_page.hide()
            self._group_page.show()
            self._full_access_row.hide()
            self._auto_mapping.hide()
            self._auto_help.hide()
            self._add_delegates_as_members.show()
            self._add_delegates_as_members_help.show()
            if not self._group_search_hits:
                self._set_distribution_list_idle_status()
        else:
            self.setWindowTitle("Shared mailbox permissions")
            self._subtitle.setText(
                "Shared mailbox permissions. Prepare, confirm, and apply through the "
                "existing Exchange safety engine."
            )
            self._step_indicator.set_resource_label("1 · Mailboxes")
            self._resource_heading.setText("Select shared mailboxes")
            self._delegates_back.setText("← Mailboxes")
            self._review_heading.setText("Shared mailbox permissions")
            self._group_page.hide()
            self._mailbox_page.show()
            self._full_access_row.show()
            self._add_delegates_as_members.hide()
            self._add_delegates_as_members_help.hide()
            self._sync_automapping()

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
        self._delegate_selector.set_graph_policy(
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
            self.invalidate(
                f"Tenant changed. {self._cleared_selections_detail()}"
            )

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
        self._delegate_selector.set_exchange_policy(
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
                f"Exchange session changed. {self._cleared_selections_detail()}"
            )
            return
        self._refresh_resource_discovery_controls()
        self._refresh_exchange_connection_display()

    def _cleared_selections_detail(self) -> str:
        if self._is_distribution_list_mode():
            return "Distribution list selections were cleared."
        return "Shared mailbox selections were cleared."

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
        self._invalidate_message = message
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
        self._mailboxes.clear()
        self._selected_mailbox_keys.clear()
        self._groups.clear()
        self._selected_group_keys.clear()
        self._group_search_hits.clear()
        self._mailbox_table.setRowCount(0)
        self._group_table.setRowCount(0)
        self._mailbox_filter.clear()
        self._group_search_box.clear()
        self._mailbox_status.clear()
        self._group_selected_summary.clear()
        self._delegate_selector.clear_all()
        self._reset_permission_controls()
        self._plan = None
        self._preflight = None
        self._scope = None
        self._execution = None
        self._confirm.clear()
        self._review_browser.clear()
        self._results_browser.clear()
        self._apply.setEnabled(False)
        self.show_resources_page()
        self._update_mailbox_continue()
        self._on_delegate_selection_changed()

    def open_clean(self) -> None:
        if not self.is_executing():
            self._invalidated = False
            self._show_banner("")
            self.reset_workflow()
            self._apply_resource_mode()
            self._refresh_exchange_connection_display()
            self._refresh_resource_discovery_controls()
        self.show()
        self.raise_()
        self.activateWindow()

    def set_preparing(self, preparing: bool) -> None:
        self._preparing = preparing
        if preparing:
            self._review_status.setText("Preparing preview…")
            self._apply.setEnabled(False)
            self._lock_navigation(True)
        else:
            self._lock_navigation(False)
            self._update_review_execute_state()

    def set_executing(self, executing: bool) -> None:
        self._executing = executing
        if executing:
            self._review_status.setText("Applying permissions…")
            self._apply.setEnabled(False)
            self._apply.setText("Applying permissions…")
            self._lock_navigation(True)
        else:
            self._lock_navigation(False)
            self._apply.setText("Apply Exchange permissions")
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
        self._preparing = False
        self._render_review()
        self.show_review_page()

    def present_results(self, execution: ActionExecutionResult | None) -> None:
        self._execution = execution
        self._executing = False
        self._preparing = False
        self._lock_navigation(False)
        self._render_results()
        self.show_results_page()

    def show_prepare_error(self, message: str) -> None:
        self._preparing = False
        self._lock_navigation(False)
        self._review_status.setText(message)
        self._show_banner(message)

    def confirmation_token_matches(self) -> bool:
        return self._confirm.text() == CONFIRMATION_TOKEN

    def show_resources_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_RESOURCES)

    def show_delegates_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_DELEGATES)
        self._update_delegate_header()
        self._update_delegate_footer()

    def show_permissions_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_PERMISSIONS)
        self._sync_automapping()
        self._update_permissions_header()
        self._update_permissions_footer()

    def show_review_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_REVIEW)

    def show_results_page(self) -> None:
        self._stack.setCurrentIndex(STUDIO_PAGE_RESULTS)

    def _lock_navigation(self, locked: bool) -> None:
        enabled = not locked
        self._delegates_back.setEnabled(enabled)
        self._delegate_continue.setEnabled(
            enabled and self._delegate_selector.has_confirmed_delegates()
        )
        self._permissions_back.setEnabled(enabled)
        self._review_continue.setEnabled(enabled and self._has_permission_change())
        self._review_back.setEnabled(enabled)
        self._refresh_resource_discovery_controls()

    def _resource_discovery_available(self) -> bool:
        if self._exchange_connecting:
            return False
        return self._resources_exchange_executable and self._exchange_connected

    def _refresh_resource_discovery_controls(self) -> None:
        busy = self.is_executing()
        executable = self._resource_discovery_available()
        self._resources_back.setEnabled(not busy)
        self._load_mailboxes_button.setEnabled(
            executable and not busy and not self._is_distribution_list_mode()
        )
        if self._is_distribution_list_mode():
            self._group_search_box.setEnabled(executable and not busy)
            self._group_show_all_button.setEnabled(
                executable and not busy and not self._group_list_all_loading
            )
        else:
            self._group_show_all_button.setEnabled(False)
        self._update_mailbox_continue()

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
            self._exchange_graph_signed_in
            and not self.is_executing()
        )

    def _set_distribution_list_idle_status(self) -> None:
        self._mailbox_status.setText(
            "Search for a distribution list or choose Show all."
        )

    def _show_banner(self, message: str) -> None:
        if message:
            self._banner.setText(message)
            self._banner.show()
        else:
            self._banner.clear()
            self._banner.hide()

    def _build_mailbox_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Select shared mailboxes")
        heading.setObjectName("PageTitle")
        self._resource_heading = heading
        self._mailbox_page = self._build_shared_mailbox_resource_panel()
        self._group_page = self._build_distribution_list_resource_panel()
        self._group_page.hide()
        self._mailbox_continue = QPushButton("Continue →")
        self._mailbox_continue.setObjectName("PrimaryAction")
        self._mailbox_continue.setEnabled(False)
        self._mailbox_continue.clicked.connect(self._goto_delegates)
        self._resources_back = QPushButton("← Back to Exchange")
        self._resources_back.clicked.connect(self._back_to_exchange)
        self._exchange_connection_status = QLabel("Exchange Online is not connected.")
        self._exchange_connection_status.setObjectName("Muted")
        self._exchange_connection_status.setWordWrap(True)
        self._exchange_connect_button = QPushButton("Connect Exchange Online")
        self._exchange_connect_button.clicked.connect(
            lambda: self.exchange_connect_requested.emit()
        )
        connection_row = QHBoxLayout()
        connection_row.addWidget(self._exchange_connection_status, 1)
        connection_row.addWidget(self._exchange_connect_button)
        footer = QHBoxLayout()
        footer.addWidget(self._resources_back)
        footer.addWidget(self._mailbox_status, 1)
        footer.addWidget(self._mailbox_continue)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addLayout(connection_row)
        layout.addWidget(self._mailbox_page, 1)
        layout.addWidget(self._group_page, 1)
        layout.addLayout(footer)
        return page

    def _build_shared_mailbox_resource_panel(self) -> QWidget:
        page = QWidget()
        self._mailbox_filter = QLineEdit()
        self._mailbox_filter.setPlaceholderText("Filter by display name or SMTP…")
        self._mailbox_filter.textChanged.connect(self._refresh_mailbox_table)
        self._load_mailboxes_button = QPushButton("Show all")
        self._load_mailboxes_button.clicked.connect(self._load_mailboxes)
        self._mailbox_status = QLabel()
        self._mailbox_status.setObjectName("Muted")
        self._mailbox_status.setWordWrap(True)
        self._mailbox_table = QTableWidget(0, 3)
        self._mailbox_table.setHorizontalHeaderLabels(
            ["Select", "Display name", "Primary SMTP"]
        )
        self._mailbox_table.itemChanged.connect(self._mailbox_selection_changed)
        row = QHBoxLayout()
        row.addWidget(self._mailbox_filter, 1)
        row.addWidget(self._load_mailboxes_button)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self._mailbox_table, 1)
        return page

    def _build_distribution_list_resource_panel(self) -> QWidget:
        page = QWidget()
        self._group_search_box = QLineEdit()
        self._group_search_box.setPlaceholderText(
            "Search distribution lists by name, alias, or email…"
        )
        self._group_search_box.textChanged.connect(self._on_group_search_text_changed)
        self._group_show_all_button = QPushButton("Show all")
        self._group_show_all_button.clicked.connect(self._on_show_all_groups)
        search_row = QHBoxLayout()
        search_row.addWidget(self._group_search_box, 1)
        search_row.addWidget(self._group_show_all_button)
        self._group_selected_summary = QLabel("")
        self._group_selected_summary.setObjectName("Muted")
        self._group_selected_summary.setWordWrap(True)
        self._group_table = QTableWidget(0, 4)
        self._group_table.setHorizontalHeaderLabels(
            ["Select", "Display name", "Type", "Primary SMTP"]
        )
        self._group_table.itemChanged.connect(self._group_selection_changed)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(search_row)
        layout.addWidget(self._group_selected_summary)
        layout.addWidget(self._group_table, 1)
        return page

    def _build_delegate_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Select delegates")
        heading.setObjectName("PageTitle")
        self._delegate_mailbox_count = QLabel("")
        self._delegate_mailbox_count.setObjectName("Muted")
        self._delegate_mailbox_names = QLabel("")
        self._delegate_mailbox_names.setObjectName("Muted")
        self._delegate_mailbox_names.setWordWrap(True)
        self._delegate_selector = ExchangeDelegateSelectorWidget()
        self._delegates_back = QPushButton("← Mailboxes")
        self._delegates_back.clicked.connect(self.show_resources_page)
        self._delegate_footer_summary = QLabel("")
        self._delegate_footer_summary.setObjectName("Muted")
        self._delegate_continue = QPushButton("Continue →")
        self._delegate_continue.setObjectName("PrimaryAction")
        self._delegate_continue.setEnabled(False)
        self._delegate_continue.clicked.connect(self._goto_permissions)
        self._delegate_selector.selection_changed.connect(
            self._on_delegate_selection_changed
        )
        footer = QHBoxLayout()
        footer.addWidget(self._delegates_back)
        footer.addWidget(self._delegate_footer_summary, 1)
        footer.addWidget(self._delegate_continue)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(self._delegate_mailbox_count)
        layout.addWidget(self._delegate_mailbox_names)
        layout.addWidget(self._delegate_selector, 1)
        layout.addLayout(footer)
        return page

    def _build_permission_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Choose permissions")
        heading.setObjectName("PageTitle")
        context = QFrame()
        context.setObjectName("Panel")
        context_layout = QVBoxLayout(context)
        self._permissions_mailbox_count = QLabel("")
        self._permissions_delegate_count = QLabel("")
        context_layout.addWidget(self._permissions_mailbox_count)
        context_layout.addWidget(self._permissions_delegate_count)
        self._full_access = self._permission_combo()
        self._send_as = self._permission_combo()
        self._send_on_behalf = self._permission_combo()
        self._auto_mapping = QCheckBox("Auto-map mailbox in Outlook")
        self._auto_mapping.setChecked(True)
        self._auto_mapping.setToolTip(AUTOMAP_HELP)
        self._auto_help = QLabel("Applies to new Full Access grants only.")
        self._auto_help.setObjectName("Muted")
        self._auto_help.setWordWrap(True)
        self._add_delegates_as_members = QCheckBox(
            "Also add selected delegates as group members"
        )
        self._add_delegates_as_members.setChecked(True)
        self._add_delegates_as_members_help = QLabel(
            "Membership is separate from Send As / Send on Behalf. Enable this if the "
            "delegate should also appear under Members in Exchange Admin Center."
        )
        self._add_delegates_as_members_help.setObjectName("Muted")
        self._add_delegates_as_members_help.setWordWrap(True)
        self._full_access.currentIndexChanged.connect(self._on_permission_changed)
        self._send_as.currentIndexChanged.connect(self._update_permissions_footer)
        self._send_on_behalf.currentIndexChanged.connect(self._update_permissions_footer)
        matrix = QVBoxLayout()
        self._full_access_row = self._labeled_row("Full Access", self._full_access)
        matrix.addWidget(self._full_access_row)
        matrix.addWidget(self._labeled_row("Send As", self._send_as))
        matrix.addWidget(self._labeled_row("Send on Behalf", self._send_on_behalf))
        matrix.addWidget(self._add_delegates_as_members)
        matrix.addWidget(self._add_delegates_as_members_help)
        matrix.addWidget(self._auto_mapping)
        matrix.addWidget(self._auto_help)
        self._permissions_back = QPushButton("← Delegates")
        self._permissions_back.clicked.connect(self.show_delegates_page)
        self._permissions_footer_summary = QLabel("")
        self._permissions_footer_summary.setObjectName("Muted")
        self._review_continue = QPushButton("Review →")
        self._review_continue.setObjectName("PrimaryAction")
        self._review_continue.setEnabled(False)
        self._review_continue.clicked.connect(self._emit_review)
        footer = QHBoxLayout()
        footer.addWidget(self._permissions_back)
        footer.addWidget(self._permissions_footer_summary, 1)
        footer.addWidget(self._review_continue)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(context)
        layout.addLayout(matrix)
        layout.addStretch()
        layout.addLayout(footer)
        return page

    def _build_review_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Shared mailbox permissions")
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
        confirm_help = QLabel(f"Type {CONFIRMATION_TOKEN} to confirm:")
        self._confirm = QLineEdit()
        self._confirm.textChanged.connect(self._update_review_execute_state)
        self._details_toggle = QPushButton("Technical details")
        self._details_toggle.setCheckable(True)
        self._details_toggle.setFlat(True)
        self._details_toggle.toggled.connect(self._render_review)
        self._review_back = QPushButton("← Permissions")
        self._review_back.clicked.connect(self.show_permissions_page)
        self._apply = QPushButton("Apply Exchange permissions")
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
        layout.addWidget(confirm_help)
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

    def _permission_combo(self) -> QComboBox:
        combo = QComboBox()
        for label, value in (
            ("No change", ExchangePermissionOperation.NO_CHANGE),
            ("Add", ExchangePermissionOperation.GRANT),
            ("Remove", ExchangePermissionOperation.REMOVE),
        ):
            combo.addItem(label, value)
        return combo

    def _labeled_row(self, title: str, widget: QWidget) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(title))
        layout.addWidget(widget, 1)
        return row

    def _reset_permission_controls(self) -> None:
        for combo in (self._full_access, self._send_as, self._send_on_behalf):
            combo.setCurrentIndex(0)
        self._auto_mapping.setChecked(True)
        self._sync_automapping()

    def _on_page_changed(self, index: int) -> None:
        self._step_indicator.set_active(index)
        if index != STUDIO_PAGE_DELEGATES:
            self._delegate_selector.on_page_hidden()
        if index == STUDIO_PAGE_DELEGATES:
            self._update_delegate_header()
            self._update_delegate_footer()
        elif index == STUDIO_PAGE_PERMISSIONS:
            self._update_permissions_header()
            self._update_permissions_footer()

    def _on_delegate_selection_changed(self) -> None:
        self._delegate_continue.setEnabled(
            self._delegate_selector.has_confirmed_delegates()
        )
        self._update_delegate_footer()

    def _on_permission_changed(self) -> None:
        self._sync_automapping()
        self._update_permissions_footer()

    def _sync_automapping(self) -> None:
        if self._is_distribution_list_mode():
            self._auto_mapping.setVisible(False)
            self._auto_help.setVisible(False)
            self._auto_mapping.setEnabled(False)
            return
        grant = self._full_access.currentData() is ExchangePermissionOperation.GRANT
        self._auto_mapping.setEnabled(grant)
        self._auto_mapping.setVisible(grant)
        self._auto_help.setVisible(grant)
        if not grant:
            self._auto_mapping.setChecked(False)

    def _has_permission_change(self) -> bool:
        combos = (self._send_as, self._send_on_behalf)
        if not self._is_distribution_list_mode():
            combos = (self._full_access, *combos)
        for combo in combos:
            if combo.currentData() is not ExchangePermissionOperation.NO_CHANGE:
                return True
        return False

    def _update_mailbox_continue(self) -> None:
        self._mailbox_continue.setEnabled(
            bool(self._selected_resources()) and not self.is_executing()
        )

    def _update_delegate_header(self) -> None:
        resources = self._selected_resources()
        count = len(resources)
        if self._is_distribution_list_mode():
            noun = "distribution list" if count == 1 else "distribution lists"
        else:
            noun = "shared mailbox" if count == 1 else "shared mailboxes"
        self._delegate_mailbox_count.setText(f"{count} {noun} selected")
        self._delegate_mailbox_names.setText(
            _format_names(tuple(item.display_name for item in resources))
        )

    def _update_delegate_footer(self) -> None:
        resource_count = len(self._selected_resources())
        delegate_count = len(self._delegate_selector.build_target_identities())
        if self._is_distribution_list_mode():
            resource_noun = "distribution list" if resource_count == 1 else "distribution lists"
        else:
            resource_noun = "mailbox" if resource_count == 1 else "mailboxes"
        delegate_noun = "delegate" if delegate_count == 1 else "delegates"
        self._delegate_footer_summary.setText(
            f"{resource_count} {resource_noun} · {delegate_count} {delegate_noun}"
        )

    def _update_permissions_header(self) -> None:
        resources = self._selected_resources()
        delegates = self._delegate_selector.build_target_identities()
        if self._is_distribution_list_mode():
            self._permissions_mailbox_count.setText(f"Distribution lists: {len(resources)}")
        else:
            self._permissions_mailbox_count.setText(f"Mailboxes: {len(resources)}")
        self._permissions_delegate_count.setText(f"Delegates: {len(delegates)}")

    def _update_permissions_footer(self) -> None:
        parts: list[str] = []
        for kind, combo in (
            (ExchangePermissionKind.FULL_ACCESS, self._full_access),
            (ExchangePermissionKind.SEND_AS, self._send_as),
            (ExchangePermissionKind.SEND_ON_BEHALF, self._send_on_behalf),
        ):
            if (
                self._is_distribution_list_mode()
                and kind is ExchangePermissionKind.FULL_ACCESS
            ):
                continue
            operation = combo.currentData()
            if operation is ExchangePermissionOperation.NO_CHANGE:
                continue
            verb = "Add" if operation is ExchangePermissionOperation.GRANT else operation_label(operation)
            parts.append(f"{verb} {permission_label(kind)}")
        self._permissions_footer_summary.setText(
            " · ".join(parts) if parts else "No permission changes selected"
        )
        self._review_continue.setEnabled(self._has_permission_change() and not self.is_executing())

    def _load_mailboxes(self) -> None:
        if self._exchange is None or self._graph is None:
            return
        session = self._graph.session
        if session is None:
            self._mailbox_status.setText("Connect to Microsoft Graph first.")
            return
        self._tenant_id = session.tenant_id
        result = load_shared_mailbox_inventory(self._exchange, session.tenant_id)
        if isinstance(result, str):
            self._mailbox_status.setText(result)
            return
        self._mailboxes = list(result)
        self._mailbox_status.setText(f"{len(self._mailboxes)} shared mailbox(es) loaded.")
        self._refresh_mailbox_table()

    def _refresh_mailbox_table(self) -> None:
        filter_text = self._mailbox_filter.text().strip().casefold()
        self._mailbox_table.blockSignals(True)
        self._mailbox_table.setRowCount(0)
        for mailbox in self._mailboxes:
            haystack = " ".join(
                filter(None, [mailbox.display_name, mailbox.primary_smtp_address or ""])
            ).casefold()
            if filter_text and filter_text not in haystack:
                continue
            row = self._mailbox_table.rowCount()
            self._mailbox_table.insertRow(row)
            key = mailbox.exchange_identity.casefold()
            item = QTableWidgetItem()
            item.setFlags(
                item.flags()
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsEnabled
            )
            item.setCheckState(
                Qt.CheckState.Checked
                if key in self._selected_mailbox_keys
                else Qt.CheckState.Unchecked
            )
            item.setData(Qt.ItemDataRole.UserRole, key)
            self._mailbox_table.setItem(row, 0, item)
            self._mailbox_table.setItem(row, 1, QTableWidgetItem(mailbox.display_name))
            self._mailbox_table.setItem(
                row, 2, QTableWidgetItem(mailbox.primary_smtp_address or "—")
            )
        self._mailbox_table.blockSignals(False)
        self._update_mailbox_continue()

    def _mailbox_selection_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(key, str):
            return
        if item.checkState() is Qt.CheckState.Checked:
            if key not in self._selected_mailbox_keys:
                self._selected_mailbox_keys.append(key)
        elif key in self._selected_mailbox_keys:
            self._selected_mailbox_keys.remove(key)
        self._update_mailbox_continue()

    def _selected_mailboxes(self) -> tuple[SharedMailboxDelegationMailbox, ...]:
        by_key = {m.exchange_identity.casefold(): m for m in self._mailboxes}
        return tuple(
            by_key[key] for key in self._selected_mailbox_keys if key in by_key
        )

    def _selected_groups(self) -> tuple[DistributionGroupDelegationGroup, ...]:
        by_key = {self._group_key(group): group for group in self._groups}
        return tuple(
            by_key[key] for key in self._selected_group_keys if key in by_key
        )

    def _selected_resources(self) -> tuple:
        if self._is_distribution_list_mode():
            return self._selected_groups()
        return self._selected_mailboxes()

    def _group_key(self, group) -> str:
        object_id = getattr(group, "external_directory_object_id", None)
        if object_id:
            return object_id.casefold()
        return group.exchange_identity.casefold()

    def _on_group_search_text_changed(self, _text: str) -> None:
        self._group_search_timer.start()

    def _run_group_search(self) -> None:
        if not self._is_distribution_list_mode():
            return
        query = self._group_search_box.text().strip()
        if len(query) < LIVE_DISTRIBUTION_GROUP_SEARCH_MIN_CHARS:
            self._group_search_hits = []
            self._refresh_group_table()
            self._set_distribution_list_idle_status()
            return
        if self._group_search is None:
            self._mailbox_status.setText("Exchange search is not available.")
            return
        try:
            self._group_search.search_groups(query)
            self._mailbox_status.setText("Searching…")
        except ValueError as error:
            self._mailbox_status.setText(str(error))

    def _on_show_all_groups(self) -> None:
        if not self._is_distribution_list_mode():
            return
        if self._group_search is None:
            self._mailbox_status.setText("Exchange search is not available.")
            return
        self._group_list_all_loading = True
        self._refresh_resource_discovery_controls()
        self._mailbox_status.setText("Loading distribution lists…")
        try:
            self._group_search.load_all_groups()
        except ValueError as error:
            self._group_list_all_loading = False
            self._refresh_resource_discovery_controls()
            self._mailbox_status.setText(str(error))

    def _on_group_search_completed(self, payload: object) -> None:
        if not isinstance(payload, ExchangeDistributionGroupSearchPayload):
            return
        if payload.list_all:
            self._group_list_all_loading = False
            self._refresh_resource_discovery_controls()
        self._group_search_hits = list(payload.candidates)
        exact = "@" in payload.query
        dynamic_only = (
            not payload.list_all
            and exact
            and self._group_search_hits
            and all(hit.is_dynamic for hit in self._group_search_hits)
        )
        self._refresh_group_table()
        if payload.list_all:
            if not self._group_search_hits:
                self._mailbox_status.setText("No distribution lists found.")
            else:
                self._mailbox_status.setText(
                    f"{len(self._group_search_hits)} distribution lists loaded."
                )
        elif dynamic_only:
            self._mailbox_status.setText(DYNAMIC_GROUP_UNSUPPORTED)
        elif not self._group_search_hits:
            self._mailbox_status.setText("No matching distribution lists.")
        else:
            self._mailbox_status.setText(
                f"{len(self._group_search_hits)} result(s)."
            )
        self._update_group_selected_summary()

    def _on_group_search_failed(self, message: str) -> None:
        self._group_list_all_loading = False
        self._refresh_resource_discovery_controls()
        self._mailbox_status.setText(message)

    def _refresh_group_table(self) -> None:
        self._group_table.setUpdatesEnabled(False)
        self._group_table.blockSignals(True)
        self._group_table.setRowCount(0)
        for row, hit in enumerate(self._group_search_hits):
            self._group_table.insertRow(row)
            selectable = not hit.is_dynamic
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                if selectable
                else Qt.ItemFlag.ItemIsEnabled
            )
            key = self._group_key(hit)
            checked = selectable and key in self._selected_group_keys
            check.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            check.setData(Qt.ItemDataRole.UserRole, key)
            self._group_table.setItem(row, 0, check)
            name = QTableWidgetItem(hit.display_name)
            kind = QTableWidgetItem(group_type_label(hit.recipient_type_details))
            smtp = QTableWidgetItem(hit.primary_smtp_address or "")
            if not selectable:
                name.setToolTip(DYNAMIC_GROUP_UNSUPPORTED)
            self._group_table.setItem(row, 1, name)
            self._group_table.setItem(row, 2, kind)
            self._group_table.setItem(row, 3, smtp)
            if selectable:
                self._remember_group(hit)
        self._group_table.blockSignals(False)
        self._group_table.setUpdatesEnabled(True)
        self._update_mailbox_continue()
        self._update_group_selected_summary()

    def _remember_group(self, hit: ExchangeDistributionGroupSearchResult) -> None:
        group = DistributionGroupDelegationGroup(
            exchange_identity=hit.exchange_identity,
            display_name=hit.display_name,
            alias=hit.alias,
            primary_smtp_address=hit.primary_smtp_address,
            external_directory_object_id=hit.external_directory_object_id,
            recipient_type_details=hit.recipient_type_details,
            is_dir_synced=hit.is_dir_synced,
        )
        key = self._group_key(group)
        existing = {self._group_key(item): item for item in self._groups}
        existing[key] = group
        self._groups = list(existing.values())

    def _group_selection_changed(self, item) -> None:
        if item.column() != 0:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if not key:
            return
        if item.checkState() is Qt.CheckState.Checked:
            if key not in self._selected_group_keys:
                self._selected_group_keys.append(key)
        elif key in self._selected_group_keys:
            self._selected_group_keys.remove(key)
        self._update_mailbox_continue()
        self._update_group_selected_summary()

    def _update_group_selected_summary(self) -> None:
        groups = self._selected_groups()
        count = len(groups)
        noun = "distribution list" if count == 1 else "distribution lists"
        names = _format_names(tuple(group.display_name for group in groups))
        if count:
            self._group_selected_summary.setText(f"{count} {noun} selected · {names}")
        else:
            self._group_selected_summary.setText("0 distribution lists selected")

    def _goto_delegates(self) -> None:
        if not self._selected_resources():
            if self._is_distribution_list_mode():
                self._mailbox_status.setText("Select at least one distribution list.")
            else:
                self._mailbox_status.setText("Select at least one shared mailbox.")
            return
        self.show_delegates_page()

    def _goto_permissions(self) -> None:
        if not self._delegate_selector.has_confirmed_delegates():
            return
        self.show_permissions_page()

    def _emit_review(self) -> None:
        if not self._has_permission_change():
            return
        delegates = self._delegate_selector.build_target_identities()
        if not delegates:
            return
        self._invalidated = False
        self._show_banner("")
        send_as = SharedMailboxPermissionChange(
            ExchangePermissionKind.SEND_AS,
            self._send_as.currentData(),
        )
        send_on_behalf = SharedMailboxPermissionChange(
            ExchangePermissionKind.SEND_ON_BEHALF,
            self._send_on_behalf.currentData(),
        )
        if self._is_distribution_list_mode():
            groups = self._selected_groups()
            if not groups:
                return
            self.review_requested.emit(
                DistributionListReviewRequest(
                    groups=groups,
                    delegate_identities=delegates,
                    send_as=send_as,
                    send_on_behalf=send_on_behalf,
                    add_delegates_as_members=self._add_delegates_as_members.isChecked(),
                )
            )
            return
        mailboxes = self._selected_mailboxes()
        if not mailboxes:
            return
        self.review_requested.emit(
            SharedMailboxReviewRequest(
                mailboxes=mailboxes,
                delegate_identities=delegates,
                full_access=SharedMailboxPermissionChange(
                    ExchangePermissionKind.FULL_ACCESS,
                    self._full_access.currentData(),
                    auto_mapping=self._auto_mapping.isChecked(),
                ),
                send_as=send_as,
                send_on_behalf=send_on_behalf,
            )
        )

    def _emit_execute(self) -> None:
        if self._invalidated or not self.confirmation_token_matches():
            return
        if self._plan is None or self._preflight is None or not self._preflight.ready_for_preview:
            return
        self.execute_requested.emit()

    def _update_review_execute_state(self) -> None:
        blocked = bool(self._preflight and self._preflight.blocked_reason)
        ready = bool(
            self._plan is not None
            and self._preflight is not None
            and self._preflight.ready_for_preview
            and self._scope is not None
            and not blocked
            and not self._invalidated
            and not self.is_executing()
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
        if isinstance(scope, DistributionGroupDelegationScope):
            resource_ids = {t.group.exchange_identity.casefold() for t in scope.targets}
            resource_label = "Distribution lists"
        else:
            resource_ids = {t.mailbox.exchange_identity.casefold() for t in scope.targets}
            resource_label = "Mailboxes"
        delegate_ids = {t.delegate.object_id.casefold() for t in scope.targets}
        self._review_counts.setText(
            f"{resource_label}: {len(resource_ids)}    Delegates: {len(delegate_ids)}    "
            f"Changes: {len(scope.mutations)}"
        )
        operator = plan.operator.user_principal_name or plan.operator.display_name
        self._review_meta.setText(
            f"Exchange tenant: {plan.tenant_id}    Operator: {operator}    "
            f"Mutations: {len(scope.mutations)}"
        )
        if preflight and preflight.blocked_reason:
            self._review_blocked.setText(f"Blocked: {preflight.blocked_reason}")
        else:
            self._review_blocked.clear()
        html = ["<div>"]
        if isinstance(scope, DistributionGroupDelegationScope):
            checked = "☑" if scope.add_delegates_as_members else "☐"
            html.append("<h3>Group membership</h3>")
            html.append(
                f"<p>{checked} Also add selected delegates as group members</p>"
            )
            html.append(
                "<p><span>Members receive the group's mail according to the group's "
                "delivery configuration. Delegation does not require membership.</span></p>"
            )
        grouped = _group_plan_targets(plan.targets)
        for mailbox, delegates in grouped.items():
            html.append(f"<h3>{_escape(mailbox)}</h3>")
            for delegate, rows in delegates.items():
                html.append(f"<p><b>{_escape(delegate)}</b></p>")
                html.append("<ul>")
                for item in _sort_exchange_result_rows(rows):
                    kind = _result_kind_label_from_plan(item)
                    if item.planned_change in _NO_CHANGE_PLANNED:
                        html.append(
                            f"<li style='opacity:0.55'>{_escape(kind)}"
                            f" — {_escape(item.planned_change)}</li>"
                        )
                        continue
                    warning = ""
                    if item.warnings:
                        warning = f"<br><span>{_escape(' · '.join(item.warnings))}</span>"
                    block = ""
                    if item.block_reason:
                        block = f"<br><span>{_escape(item.block_reason)}</span>"
                    html.append(
                        f"<li><b>{_escape(kind)}</b><br>"
                        f"Current: {_escape(item.current_state)}<br>"
                        f"Planned: {_escape(_planned_verb(item.planned_change))}"
                        f"{warning}{block}</li>"
                    )
                html.append("</ul>")
        if self._details_toggle.isChecked():
            html.append("<hr><p><b>Technical details</b></p>")
            html.append(f"<p>Operation ID: {_escape(plan.operation_id)}</p>")
        html.append("</div>")
        self._review_browser.setHtml("".join(html))
        self._update_review_execute_state()

    def _render_results(self) -> None:
        execution = self._execution
        if execution is None:
            self._results_browser.setHtml("<p>No results yet.</p>")
            return
        counts = {
            "success": 0,
            "failed": 0,
            "uncertain": 0,
            "skipped": 0,
        }
        for item in execution.target_results:
            if (
                item.outcome is TargetOutcome.SUCCEEDED
                and item.verification is VerificationState.VERIFIED_SUCCESS
            ):
                counts["success"] += 1
            elif item.outcome is TargetOutcome.FAILED:
                counts["failed"] += 1
            elif item.outcome is TargetOutcome.UNCERTAIN:
                counts["uncertain"] += 1
            elif item.outcome is TargetOutcome.SKIPPED:
                counts["skipped"] += 1
        self._results_summary.setText(
            f"Successful: {counts['success']}    Failed: {counts['failed']}    "
            f"Uncertain: {counts['uncertain']}    Skipped: {counts['skipped']}"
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
        for mailbox, delegates in grouped.items():
            html.append(f"<h3>{_escape(mailbox)}</h3>")
            for delegate, rows in delegates.items():
                html.append(f"<p><b>{_escape(delegate)}</b></p>")
                for item in _sort_exchange_result_rows(rows):
                    if (
                        isinstance(self._scope, DistributionGroupDelegationScope)
                        and not self._scope.add_delegates_as_members
                        and _permission_kind(item.target.exchange_permission_kind)
                        is ExchangePermissionKind.GROUP_MEMBERSHIP
                    ):
                        continue
                    kind = _result_kind_label(item)
                    mark = _result_mark(item)
                    state_line = _escape(_result_state_label(item))
                    verify_line = _verification_short(item)
                    if verify_line:
                        html.append(
                            f"<p>{mark} <b>{_escape(kind)}</b><br>"
                            f"{state_line}<br>"
                            f"{_escape(verify_line)}</p>"
                        )
                    else:
                        html.append(
                            f"<p>{mark} <b>{_escape(kind)}</b><br>{state_line}</p>"
                        )
                    if item.safe_error:
                        html.append(
                            "<p style='white-space:pre-wrap; margin-left:12px'>"
                            f"{_escape(item.safe_error)}</p>"
                        )
                    if self._results_details_toggle.isChecked():
                        mutation_ack = (
                            "yes"
                            if item.outcome is not TargetOutcome.BLOCKED
                            and item.outcome is not TargetOutcome.SKIPPED
                            and item.outcome is not TargetOutcome.NO_CHANGE
                            else "n/a"
                        )
                        html.append(
                            "<p style='opacity:0.75; margin-left:12px'>"
                            f"Outcome: {_escape(item.outcome.value)}<br>"
                            f"Verification: {_escape(_verification_short(item) or item.verification.value)}<br>"
                            f"Mutation acknowledged: {_escape(mutation_ack)}<br>"
                            f"Exchange request ID: {_escape(item.request_id or '—')}<br>"
                            f"Operation ID: {_escape(execution.operation_id)}<br>"
                            f"Pre-state: {_escape(item.pre_state or '—')}<br>"
                            f"Requested change: {_escape(item.requested_change or '—')}"
                            "</p>"
                        )
        if isinstance(self._scope, DistributionGroupDelegationScope):
            html.append(
                "<p style='opacity:0.75; margin-top:16px'>"
                "Exchange Admin Center shows membership and delegation separately. "
                "Members appear under Members; Send As / Send on Behalf appear under "
                "Settings → Manage delegates.</p>"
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
        if self.is_executing():
            event.ignore()
            self._review_status.setText(
                "Permissions are still being applied. The window will stay open."
            )
            return
        self._saved_size = self.size()
        super().closeEvent(event)
        if event.isAccepted():
            self.workflow_closed.emit()

    def showEvent(self, event) -> None:  # noqa: N802
        if self._saved_size is not None:
            self.resize(self._saved_size)
        super().showEvent(event)


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
