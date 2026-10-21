"""Shared mailbox delegation workflow (mailboxes → delegates → permissions → review)."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.shared_mailbox_delegation import (
    AUTOMAP_HELP,
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegationMailbox,
    SharedMailboxPermissionChange,
    operation_label,
    permission_label,
)
from mono365.actions.shared_mailbox_delegation_prepare import load_shared_mailbox_inventory
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity
from mono365.ui.exchange_delegate_selector import ExchangeDelegateSelectorWidget
from mono365.ui.exchange_delegate_search_state import ExchangeDelegateSearchController

WORKFLOW_PAGE_MAILBOXES = 0
WORKFLOW_PAGE_DELEGATES = 1
WORKFLOW_PAGE_PERMISSIONS = 2


@dataclass(frozen=True, slots=True)
class SharedMailboxReviewRequest:
    mailboxes: tuple[SharedMailboxDelegationMailbox, ...]
    delegate_identities: tuple[TargetIdentity, ...]
    full_access: SharedMailboxPermissionChange
    send_as: SharedMailboxPermissionChange
    send_on_behalf: SharedMailboxPermissionChange


class _WorkflowStepIndicator(QWidget):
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
        ):
            label = QLabel(text)
            self._labels.append(label)
            row.addWidget(label)
        row.addStretch()
        self.set_active(WORKFLOW_PAGE_MAILBOXES)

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


def _format_name_summary(names: tuple[str, ...]) -> str:
    labels = [name for name in names if name]
    if not labels:
        return ""
    if len(labels) <= 3:
        return " · ".join(labels)
    extra = len(labels) - 3
    return f"{labels[0]} · {labels[1]} · {labels[2]} · +{extra} more"


class SharedMailboxPermissionsView(QWidget):
    back_requested = pyqtSignal()
    review_requested = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._exchange: ExchangeSessionService | None = None
        self._graph: GraphSessionService | None = None
        self._tenant_id: str | None = None
        self._graph_tenant_id: str | None = None
        self._exchange_connected = False
        self._exchange_epoch: int | None = None
        self._mailboxes: list[SharedMailboxDelegationMailbox] = []
        self._selected_mailbox_keys: list[str] = []

        back = QPushButton("← Exchange")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Shared mailbox permissions")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Select shared mailboxes, choose delegates, then grant or remove "
            "Full Access, Send As, and Send on Behalf. Review stays in Action Center."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        self._step_indicator = _WorkflowStepIndicator()
        self._stack = QStackedWidget()
        self._mailbox_page = self._build_mailbox_page()
        self._delegate_page = self._build_delegate_page()
        self._permission_page = self._build_permission_page()
        self._stack.addWidget(self._mailbox_page)
        self._stack.addWidget(self._delegate_page)
        self._stack.addWidget(self._permission_page)
        self._stack.currentChanged.connect(self._on_workflow_page_changed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self._step_indicator)
        layout.addWidget(self._stack, 1)
        self.show_mailboxes_page()

    @property
    def workflow_page(self) -> int:
        return self._stack.currentIndex()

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
            self.reset_workflow()
            return
        self._on_delegate_selection_changed()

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
        if not connected or tenant_changed or epoch_changed:
            self.reset_workflow()
            return
        self._on_delegate_selection_changed()

    def set_exchange_executable(self, executable: bool) -> None:
        self._load_mailboxes_button.setEnabled(executable)
        if not executable:
            self.reset_workflow()

    def begin_new_operation(self) -> None:
        self.reset_workflow()

    def reset_workflow(self) -> None:
        self._mailboxes.clear()
        self._selected_mailbox_keys.clear()
        self._mailbox_table.setRowCount(0)
        self._mailbox_filter.clear()
        self._mailbox_status.clear()
        self._delegate_selector.clear_all()
        self._reset_permission_controls()
        self.show_mailboxes_page()
        self._update_mailbox_continue()
        self._on_delegate_selection_changed()

    def show_mailboxes_page(self) -> None:
        self._stack.setCurrentIndex(WORKFLOW_PAGE_MAILBOXES)
        self._step_indicator.set_active(WORKFLOW_PAGE_MAILBOXES)
        self._update_mailbox_continue()

    def show_delegates_page(self) -> None:
        self._stack.setCurrentIndex(WORKFLOW_PAGE_DELEGATES)
        self._step_indicator.set_active(WORKFLOW_PAGE_DELEGATES)
        self._update_delegate_header()
        self._update_delegate_footer()

    def show_permissions_page(self) -> None:
        self._stack.setCurrentIndex(WORKFLOW_PAGE_PERMISSIONS)
        self._step_indicator.set_active(WORKFLOW_PAGE_PERMISSIONS)
        self._sync_automapping()
        self._update_permissions_header()
        self._update_permissions_footer()

    def _build_mailbox_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Mailboxes")
        heading.setObjectName("PageTitle")
        hint = QLabel(
            "Select one or more shared mailboxes. Inventory is loaded from "
            "Exchange Online (RecipientTypeDetails SharedMailbox only)."
        )
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        self._mailbox_filter = QLineEdit()
        self._mailbox_filter.setPlaceholderText("Filter by display name or SMTP…")
        self._mailbox_filter.textChanged.connect(self._refresh_mailbox_table)
        self._load_mailboxes_button = QPushButton("Load shared mailboxes")
        self._load_mailboxes_button.clicked.connect(self._load_mailboxes)
        self._mailbox_status = QLabel()
        self._mailbox_status.setWordWrap(True)
        self._mailbox_status.setObjectName("Muted")
        self._mailbox_table = QTableWidget(0, 3)
        self._mailbox_table.setHorizontalHeaderLabels(
            ["Select", "Display name", "Primary SMTP"]
        )
        self._mailbox_table.itemChanged.connect(self._mailbox_selection_changed)
        self._mailbox_continue = QPushButton("Continue to delegates →")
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
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(hint)
        layout.addLayout(row)
        layout.addWidget(self._mailbox_table, 1)
        layout.addLayout(footer)
        return page

    def _build_delegate_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Delegates")
        heading.setObjectName("PageTitle")
        help_text = QLabel(
            "Search Exchange recipients and confirm at least one UserMailbox "
            "delegate. Paste multiple users only when you need bulk Graph resolution."
        )
        help_text.setObjectName("Muted")
        help_text.setWordWrap(True)
        self._delegate_mailbox_count = QLabel("")
        self._delegate_mailbox_count.setObjectName("Muted")
        self._delegate_mailbox_names = QLabel("")
        self._delegate_mailbox_names.setObjectName("Muted")
        self._delegate_mailbox_names.setWordWrap(True)
        self._delegate_selector = ExchangeDelegateSelectorWidget()
        self._delegates_back = QPushButton("← Mailboxes")
        self._delegates_back.clicked.connect(self.show_mailboxes_page)
        self._delegate_footer_summary = QLabel("")
        self._delegate_footer_summary.setObjectName("Muted")
        self._delegate_continue = QPushButton("Continue to permissions →")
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
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(help_text)
        layout.addWidget(self._delegate_mailbox_count)
        layout.addWidget(self._delegate_mailbox_names)
        layout.addWidget(self._delegate_selector, 1)
        layout.addLayout(footer)
        return page

    def _build_permission_page(self) -> QWidget:
        page = QWidget()
        heading = QLabel("Permissions")
        heading.setObjectName("PageTitle")
        help_text = QLabel(
            "Choose Add or Remove for each permission. Changes apply to every "
            "selected mailbox × delegate pair."
        )
        help_text.setObjectName("Muted")
        help_text.setWordWrap(True)
        self._permissions_mailbox_count = QLabel("")
        self._permissions_mailbox_count.setObjectName("Muted")
        self._permissions_mailbox_names = QLabel("")
        self._permissions_mailbox_names.setObjectName("Muted")
        self._permissions_mailbox_names.setWordWrap(True)
        self._permissions_delegate_count = QLabel("")
        self._permissions_delegate_count.setObjectName("Muted")
        self._permissions_delegate_names = QLabel("")
        self._permissions_delegate_names.setObjectName("Muted")
        self._permissions_delegate_names.setWordWrap(True)

        box = QGroupBox("Permission changes")
        inner = QVBoxLayout(box)
        self._full_access = self._permission_combo()
        self._send_as = self._permission_combo()
        self._send_on_behalf = self._permission_combo()
        self._auto_mapping = QCheckBox("Auto-map mailbox in Outlook")
        self._auto_mapping.setChecked(True)
        self._auto_mapping.setToolTip(AUTOMAP_HELP)
        auto_help = QLabel("Auto-mapping applies to new Full Access grants only.")
        auto_help.setObjectName("Muted")
        auto_help.setWordWrap(True)
        self._full_access.currentIndexChanged.connect(self._on_permission_changed)
        self._send_as.currentIndexChanged.connect(self._update_permissions_footer)
        self._send_on_behalf.currentIndexChanged.connect(self._update_permissions_footer)
        inner.addWidget(self._labeled_row("Full Access", self._full_access))
        inner.addWidget(self._labeled_row("Send As", self._send_as))
        inner.addWidget(self._labeled_row("Send on Behalf", self._send_on_behalf))
        inner.addWidget(self._auto_mapping)
        inner.addWidget(auto_help)

        self._permissions_back = QPushButton("← Delegates")
        self._permissions_back.clicked.connect(self.show_delegates_page)
        self._permissions_footer_summary = QLabel("")
        self._permissions_footer_summary.setObjectName("Muted")
        self._permissions_footer_summary.setWordWrap(True)
        self._review = QPushButton("Review in Action Center →")
        self._review.setObjectName("PrimaryAction")
        self._review.clicked.connect(self._emit_review)
        footer = QHBoxLayout()
        footer.addWidget(self._permissions_back)
        footer.addWidget(self._permissions_footer_summary, 1)
        footer.addWidget(self._review)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(help_text)
        layout.addWidget(self._permissions_mailbox_count)
        layout.addWidget(self._permissions_mailbox_names)
        layout.addWidget(self._permissions_delegate_count)
        layout.addWidget(self._permissions_delegate_names)
        layout.addWidget(box)
        layout.addStretch()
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

    def _on_permission_changed(self) -> None:
        self._sync_automapping()
        self._update_permissions_footer()

    def _sync_automapping(self) -> None:
        grant = self._full_access.currentData() is ExchangePermissionOperation.GRANT
        self._auto_mapping.setEnabled(grant)
        if not grant:
            self._auto_mapping.setChecked(False)

    def _on_workflow_page_changed(self, index: int) -> None:
        self._step_indicator.set_active(index)
        if index != WORKFLOW_PAGE_DELEGATES:
            self._delegate_selector.on_page_hidden()
        if index == WORKFLOW_PAGE_DELEGATES:
            self._update_delegate_header()
            self._update_delegate_footer()
        elif index == WORKFLOW_PAGE_PERMISSIONS:
            self._update_permissions_header()
            self._update_permissions_footer()

    def _on_delegate_selection_changed(self) -> None:
        self._update_delegate_continue()
        self._update_delegate_footer()
        if self.workflow_page == WORKFLOW_PAGE_PERMISSIONS:
            self._update_permissions_header()

    def _update_delegate_continue(self) -> None:
        self._delegate_continue.setEnabled(
            self._delegate_selector.has_confirmed_delegates()
        )

    def _update_mailbox_continue(self) -> None:
        count = len(self._selected_mailboxes())
        self._mailbox_continue.setEnabled(count > 0)

    def _update_delegate_header(self) -> None:
        mailboxes = self._selected_mailboxes()
        count = len(mailboxes)
        noun = "shared mailbox" if count == 1 else "shared mailboxes"
        self._delegate_mailbox_count.setText(f"{count} {noun} selected")
        names = tuple(mailbox.display_name for mailbox in mailboxes)
        self._delegate_mailbox_names.setText(_format_name_summary(names))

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
        mailbox_count = len(mailboxes)
        delegate_count = len(delegates)
        mailbox_noun = "shared mailbox" if mailbox_count == 1 else "shared mailboxes"
        delegate_noun = "delegate" if delegate_count == 1 else "delegates"
        self._permissions_mailbox_count.setText(f"{mailbox_count} {mailbox_noun} selected")
        self._permissions_mailbox_names.setText(
            _format_name_summary(tuple(mailbox.display_name for mailbox in mailboxes))
        )
        self._permissions_delegate_count.setText(f"{delegate_count} {delegate_noun} selected")
        self._permissions_delegate_names.setText(
            _format_name_summary(tuple(identity.display_label for identity in delegates))
        )

    def _update_permissions_footer(self) -> None:
        self._permissions_footer_summary.setText(self._permission_operation_summary())

    def _permission_operation_summary(self) -> str:
        parts: list[str] = []
        for kind, combo in (
            (ExchangePermissionKind.FULL_ACCESS, self._full_access),
            (ExchangePermissionKind.SEND_AS, self._send_as),
            (ExchangePermissionKind.SEND_ON_BEHALF, self._send_on_behalf),
        ):
            operation = combo.currentData()
            if operation is ExchangePermissionOperation.NO_CHANGE:
                continue
            if not isinstance(operation, ExchangePermissionOperation):
                continue
            verb = "Add" if operation is ExchangePermissionOperation.GRANT else operation_label(operation)
            parts.append(f"{verb} {permission_label(kind)}")
        if not parts:
            return "No permission changes selected"
        return " · ".join(parts)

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
                filter(
                    None,
                    [
                        mailbox.display_name,
                        mailbox.primary_smtp_address or "",
                    ],
                )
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
            checked = key in self._selected_mailbox_keys
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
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
            by_key[key]
            for key in self._selected_mailbox_keys
            if key in by_key
        )

    def _goto_delegates(self) -> None:
        if not self._selected_mailboxes():
            self._mailbox_status.setText("Select at least one shared mailbox.")
            self._update_mailbox_continue()
            return
        self.show_delegates_page()

    def _goto_permissions(self) -> None:
        if not self._delegate_selector.has_confirmed_delegates():
            return
        self.show_permissions_page()

    def _build_permission_changes(self) -> tuple[SharedMailboxPermissionChange, ...]:
        full = SharedMailboxPermissionChange(
            ExchangePermissionKind.FULL_ACCESS,
            self._full_access.currentData(),
            auto_mapping=self._auto_mapping.isChecked(),
        )
        send_as = SharedMailboxPermissionChange(
            ExchangePermissionKind.SEND_AS,
            self._send_as.currentData(),
        )
        behalf = SharedMailboxPermissionChange(
            ExchangePermissionKind.SEND_ON_BEHALF,
            self._send_on_behalf.currentData(),
        )
        return (full, send_as, behalf)

    def _emit_review(self) -> None:
        mailboxes = self._selected_mailboxes()
        delegates = self._delegate_selector.build_target_identities()
        if not delegates:
            return
        changes = self._build_permission_changes()
        request = SharedMailboxReviewRequest(
            mailboxes=mailboxes,
            delegate_identities=delegates,
            full_access=changes[0],
            send_as=changes[1],
            send_on_behalf=changes[2],
        )
        self.review_requested.emit(request)
