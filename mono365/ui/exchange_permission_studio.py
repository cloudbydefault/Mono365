"""Exchange Permission Studio — dedicated workflow window around the safe engine."""

from __future__ import annotations

from collections import OrderedDict

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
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
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.session import GraphSessionService
from mono365.ui.exchange_delegate_search_state import ExchangeDelegateSearchController
from mono365.ui.exchange_delegate_selector import ExchangeDelegateSelectorWidget
from mono365.ui.views.shared_mailbox_permissions import SharedMailboxReviewRequest

STUDIO_PAGE_RESOURCES = 0
STUDIO_PAGE_DELEGATES = 1
STUDIO_PAGE_PERMISSIONS = 2
STUDIO_PAGE_REVIEW = 3
STUDIO_PAGE_RESULTS = 4

def _permission_kind(value: str | None) -> ExchangePermissionKind:
    try:
        return ExchangePermissionKind(value or ExchangePermissionKind.FULL_ACCESS.value)
    except ValueError:
        return ExchangePermissionKind.FULL_ACCESS


_NO_CHANGE_PLANNED = frozenset({"No change", "Already granted", "Already absent"})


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
    if result.outcome is TargetOutcome.SUCCEEDED:
        return "✓"
    if result.outcome is TargetOutcome.NO_CHANGE:
        return "–"
    if result.outcome is TargetOutcome.FAILED:
        return "✕"
    if result.outcome is TargetOutcome.UNCERTAIN:
        return "?"
    if result.outcome is TargetOutcome.SKIPPED:
        return "–"
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "…"
    return "✕"


def _result_state_label(result: ActionTargetResult) -> str:
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "Delayed"
    if result.outcome is TargetOutcome.NO_CHANGE:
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
        return "Verified"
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

        title = QLabel("Exchange Permission Studio")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Shared mailbox permissions. Prepare, confirm, and apply through the "
            "existing Exchange safety engine."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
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
            self.invalidate("Tenant changed. Shared mailbox selections were cleared.")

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
            return
        if tenant_changed or epoch_changed:
            self.invalidate(
                "Exchange session changed. Shared mailbox selections were cleared."
            )

    def set_exchange_executable(self, executable: bool) -> None:
        self._load_mailboxes_button.setEnabled(executable)
        if not executable:
            self.invalidate("Exchange Online is not available for this tenant.")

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
        self._mailbox_table.setRowCount(0)
        self._mailbox_filter.clear()
        self._mailbox_status.clear()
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
        scope: SharedMailboxDelegationScope | None,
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
        self._mailbox_continue.setEnabled(enabled and bool(self._selected_mailboxes()))
        self._delegates_back.setEnabled(enabled)
        self._delegate_continue.setEnabled(
            enabled and self._delegate_selector.has_confirmed_delegates()
        )
        self._permissions_back.setEnabled(enabled)
        self._review_continue.setEnabled(enabled and self._has_permission_change())
        self._review_back.setEnabled(enabled)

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
        self._mailbox_filter = QLineEdit()
        self._mailbox_filter.setPlaceholderText("Filter by display name or SMTP…")
        self._mailbox_filter.textChanged.connect(self._refresh_mailbox_table)
        self._load_mailboxes_button = QPushButton("Load shared mailboxes")
        self._load_mailboxes_button.clicked.connect(self._load_mailboxes)
        self._mailbox_status = QLabel()
        self._mailbox_status.setObjectName("Muted")
        self._mailbox_status.setWordWrap(True)
        self._mailbox_table = QTableWidget(0, 3)
        self._mailbox_table.setHorizontalHeaderLabels(
            ["Select", "Display name", "Primary SMTP"]
        )
        self._mailbox_table.itemChanged.connect(self._mailbox_selection_changed)
        self._mailbox_continue = QPushButton("Continue →")
        self._mailbox_continue.setObjectName("PrimaryAction")
        self._mailbox_continue.setEnabled(False)
        self._mailbox_continue.clicked.connect(self._goto_delegates)
        row = QHBoxLayout()
        row.addWidget(self._mailbox_filter, 1)
        row.addWidget(self._load_mailboxes_button)
        footer = QHBoxLayout()
        footer.addWidget(self._mailbox_status, 1)
        footer.addWidget(self._mailbox_continue)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addLayout(row)
        layout.addWidget(self._mailbox_table, 1)
        layout.addLayout(footer)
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
        self._full_access.currentIndexChanged.connect(self._on_permission_changed)
        self._send_as.currentIndexChanged.connect(self._update_permissions_footer)
        self._send_on_behalf.currentIndexChanged.connect(self._update_permissions_footer)
        matrix = QVBoxLayout()
        matrix.addWidget(self._labeled_row("Full Access", self._full_access))
        matrix.addWidget(self._labeled_row("Send As", self._send_as))
        matrix.addWidget(self._labeled_row("Send on Behalf", self._send_on_behalf))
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
        grant = self._full_access.currentData() is ExchangePermissionOperation.GRANT
        self._auto_mapping.setEnabled(grant)
        self._auto_mapping.setVisible(grant)
        self._auto_help.setVisible(grant)
        if not grant:
            self._auto_mapping.setChecked(False)

    def _has_permission_change(self) -> bool:
        for combo in (self._full_access, self._send_as, self._send_on_behalf):
            if combo.currentData() is not ExchangePermissionOperation.NO_CHANGE:
                return True
        return False

    def _update_mailbox_continue(self) -> None:
        self._mailbox_continue.setEnabled(bool(self._selected_mailboxes()) and not self.is_executing())

    def _update_delegate_header(self) -> None:
        mailboxes = self._selected_mailboxes()
        count = len(mailboxes)
        noun = "shared mailbox" if count == 1 else "shared mailboxes"
        self._delegate_mailbox_count.setText(f"{count} {noun} selected")
        self._delegate_mailbox_names.setText(
            _format_names(tuple(mailbox.display_name for mailbox in mailboxes))
        )

    def _update_delegate_footer(self) -> None:
        mailbox_count = len(self._selected_mailboxes())
        delegate_count = len(self._delegate_selector.build_target_identities())
        mailbox_noun = "mailbox" if mailbox_count == 1 else "mailboxes"
        delegate_noun = "delegate" if delegate_count == 1 else "delegates"
        self._delegate_footer_summary.setText(
            f"{mailbox_count} {mailbox_noun} · {delegate_count} {delegate_noun}"
        )

    def _update_permissions_header(self) -> None:
        mailboxes = self._selected_mailboxes()
        delegates = self._delegate_selector.build_target_identities()
        self._permissions_mailbox_count.setText(f"Mailboxes: {len(mailboxes)}")
        self._permissions_delegate_count.setText(f"Delegates: {len(delegates)}")

    def _update_permissions_footer(self) -> None:
        parts: list[str] = []
        for kind, combo in (
            (ExchangePermissionKind.FULL_ACCESS, self._full_access),
            (ExchangePermissionKind.SEND_AS, self._send_as),
            (ExchangePermissionKind.SEND_ON_BEHALF, self._send_on_behalf),
        ):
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

    def _goto_delegates(self) -> None:
        if not self._selected_mailboxes():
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
        mailboxes = self._selected_mailboxes()
        delegates = self._delegate_selector.build_target_identities()
        if not delegates:
            return
        self._invalidated = False
        self._show_banner("")
        changes = (
            SharedMailboxPermissionChange(
                ExchangePermissionKind.FULL_ACCESS,
                self._full_access.currentData(),
                auto_mapping=self._auto_mapping.isChecked(),
            ),
            SharedMailboxPermissionChange(
                ExchangePermissionKind.SEND_AS,
                self._send_as.currentData(),
            ),
            SharedMailboxPermissionChange(
                ExchangePermissionKind.SEND_ON_BEHALF,
                self._send_on_behalf.currentData(),
            ),
        )
        self.review_requested.emit(
            SharedMailboxReviewRequest(
                mailboxes=mailboxes,
                delegate_identities=delegates,
                full_access=changes[0],
                send_as=changes[1],
                send_on_behalf=changes[2],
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
        mailbox_ids = {t.mailbox.exchange_identity.casefold() for t in scope.targets}
        delegate_ids = {t.delegate.object_id.casefold() for t in scope.targets}
        self._review_counts.setText(
            f"Mailboxes: {len(mailbox_ids)}    Delegates: {len(delegate_ids)}    "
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
        grouped = _group_plan_targets(plan.targets)
        for mailbox, delegates in grouped.items():
            html.append(f"<h3>{_escape(mailbox)}</h3>")
            for delegate, rows in delegates.items():
                html.append(f"<p><b>{_escape(delegate)}</b></p>")
                html.append("<ul>")
                for item in rows:
                    if item.planned_change in _NO_CHANGE_PLANNED:
                        html.append(
                            f"<li style='opacity:0.55'>{_escape(permission_label(_permission_kind(item.target.exchange_permission_kind)))}"
                            f" — {_escape(item.planned_change)}</li>"
                        )
                        continue
                    kind = permission_label(
                        _permission_kind(item.target.exchange_permission_kind)
                    )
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
            if item.outcome is TargetOutcome.SUCCEEDED:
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
                for item in rows:
                    kind = permission_label(
                        _permission_kind(item.target.exchange_permission_kind)
                    )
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
                        html.append(
                            "<p style='opacity:0.75; margin-left:12px'>"
                            f"Outcome: {_escape(item.outcome.value)}<br>"
                            f"Verification: {_escape(item.verification.value)}<br>"
                            f"Exchange request ID: {_escape(item.request_id or '—')}<br>"
                            f"Operation ID: {_escape(execution.operation_id)}<br>"
                            f"Pre-state: {_escape(item.pre_state or '—')}<br>"
                            f"Requested change: {_escape(item.requested_change or '—')}"
                            "</p>"
                        )
        html.append("</div>")
        self._results_browser.setHtml("".join(html))

    def _copy_results(self) -> None:
        QGuiApplication.clipboard().setText(self._results_browser.toPlainText())

    def _back_to_exchange(self) -> None:
        self.close()
        self.close_to_exchange.emit()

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
