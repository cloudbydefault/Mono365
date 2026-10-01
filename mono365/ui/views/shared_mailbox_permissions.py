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
)
from mono365.actions.shared_mailbox_delegation_prepare import load_shared_mailbox_inventory
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity
from mono365.ui.exchange_delegate_selector import ExchangeDelegateSelectorWidget
from mono365.ui.exchange_delegate_search_state import ExchangeDelegateSearchController

_PAGE_MAILBOXES = 0
_PAGE_DELEGATES = 1
_PAGE_PERMISSIONS = 2


@dataclass(frozen=True, slots=True)
class SharedMailboxReviewRequest:
    mailboxes: tuple[SharedMailboxDelegationMailbox, ...]
    delegate_identities: tuple[TargetIdentity, ...]
    full_access: SharedMailboxPermissionChange
    send_as: SharedMailboxPermissionChange
    send_on_behalf: SharedMailboxPermissionChange


class SharedMailboxPermissionsView(QWidget):
    back_requested = pyqtSignal()
    review_requested = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._exchange: ExchangeSessionService | None = None
        self._graph: GraphSessionService | None = None
        self._tenant_id: str | None = None
        self._mailboxes: list[SharedMailboxDelegationMailbox] = []
        self._selected_mailbox_keys: list[str] = []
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
        layout.addWidget(self._stack)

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
        self._delegate_selector.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=graph_generation,
            tenant_id=tenant_id,
        )

    def set_exchange_policy(
        self,
        *,
        connected: bool,
        tenant_id: str | None,
        exchange_epoch: int,
    ) -> None:
        self._delegate_selector.set_exchange_policy(
            connected=connected,
            tenant_id=tenant_id,
            exchange_epoch=exchange_epoch,
        )

    def set_exchange_executable(self, executable: bool) -> None:
        self._load_mailboxes_button.setEnabled(executable)
        if not executable:
            self.reset_workflow()

    def reset_workflow(self) -> None:
        self._mailboxes.clear()
        self._selected_mailbox_keys.clear()
        self._mailbox_table.setRowCount(0)
        self._mailbox_filter.clear()
        self._delegate_selector.clear_all()
        self._stack.setCurrentIndex(_PAGE_MAILBOXES)

    def _build_mailbox_page(self) -> QWidget:
        page = QWidget()
        back = QPushButton("← Exchange")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Shared mailbox permissions")
        title.setObjectName("PageTitle")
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
        self._mailbox_table = QTableWidget(0, 3)
        self._mailbox_table.setHorizontalHeaderLabels(
            ["Select", "Display name", "Primary SMTP"]
        )
        self._mailbox_table.itemChanged.connect(self._mailbox_selection_changed)
        continue_btn = QPushButton("Continue to delegates →")
        continue_btn.clicked.connect(self._goto_delegates)
        row = QHBoxLayout()
        row.addWidget(self._mailbox_filter, 1)
        row.addWidget(self._load_mailboxes_button)
        layout = QVBoxLayout(page)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addLayout(row)
        layout.addWidget(self._mailbox_status)
        layout.addWidget(self._mailbox_table, 1)
        layout.addWidget(continue_btn, alignment=Qt.AlignmentFlag.AlignRight)
        return page

    def _build_delegate_page(self) -> QWidget:
        page = QWidget()
        back = QPushButton("← Mailboxes")
        back.clicked.connect(lambda: self._stack.setCurrentIndex(_PAGE_MAILBOXES))
        self._delegate_selector = ExchangeDelegateSelectorWidget()
        self._delegate_continue = QPushButton("Continue to permissions →")
        self._delegate_continue.setEnabled(False)
        self._delegate_continue.clicked.connect(self._goto_permissions)
        self._delegate_selector.selection_changed.connect(self._update_delegate_continue)
        layout = QVBoxLayout(page)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(QLabel("Delegates"))
        layout.addWidget(self._delegate_selector, 1)
        layout.addWidget(self._delegate_continue, alignment=Qt.AlignmentFlag.AlignRight)
        return page

    def _on_workflow_page_changed(self, index: int) -> None:
        if index != _PAGE_DELEGATES:
            self._delegate_selector.on_page_hidden()

    def _update_delegate_continue(self) -> None:
        self._delegate_continue.setEnabled(
            self._delegate_selector.has_confirmed_delegates()
        )

    def _build_permission_page(self) -> QWidget:
        page = QWidget()
        back = QPushButton("← Delegates")
        back.clicked.connect(lambda: self._stack.setCurrentIndex(_PAGE_DELEGATES))
        box = QGroupBox("Permission changes (applied to every mailbox × delegate pair)")
        inner = QVBoxLayout(box)
        self._full_access = self._permission_combo()
        self._send_as = self._permission_combo()
        self._send_on_behalf = self._permission_combo()
        self._auto_mapping = QCheckBox("Auto-map mailbox in Outlook")
        self._auto_mapping.setChecked(True)
        self._auto_mapping.setToolTip(AUTOMAP_HELP)
        auto_help = QLabel(
            "Auto-mapping applies to new Full Access grants only."
        )
        auto_help.setObjectName("Muted")
        auto_help.setWordWrap(True)
        self._full_access.currentIndexChanged.connect(self._sync_automapping)
        inner.addWidget(self._labeled_row("Full Access", self._full_access))
        inner.addWidget(self._labeled_row("Send As", self._send_as))
        inner.addWidget(self._labeled_row("Send on Behalf", self._send_on_behalf))
        inner.addWidget(self._auto_mapping)
        inner.addWidget(auto_help)
        review = QPushButton("Review in Action Center →")
        review.clicked.connect(self._emit_review)
        layout = QVBoxLayout(page)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(box)
        layout.addStretch()
        layout.addWidget(review, alignment=Qt.AlignmentFlag.AlignRight)
        return page

    def _permission_combo(self) -> QComboBox:
        combo = QComboBox()
        for label, value in (
            ("No change", ExchangePermissionOperation.NO_CHANGE),
            ("Grant", ExchangePermissionOperation.GRANT),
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

    def _sync_automapping(self) -> None:
        grant = self._full_access.currentData() is ExchangePermissionOperation.GRANT
        self._auto_mapping.setEnabled(grant)
        if not grant:
            self._auto_mapping.setChecked(False)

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
            return
        self._stack.setCurrentIndex(_PAGE_DELEGATES)

    def _goto_permissions(self) -> None:
        if not self._delegate_selector.has_confirmed_delegates():
            return
        self._stack.setCurrentIndex(_PAGE_PERMISSIONS)
        self._sync_automapping()

    def _permission_change(self, combo: QComboBox) -> SharedMailboxPermissionChange:
        operation = combo.currentData()
        assert isinstance(operation, ExchangePermissionOperation)
        return SharedMailboxPermissionChange(
            permission=ExchangePermissionKind.FULL_ACCESS,
            operation=operation,
            auto_mapping=self._auto_mapping.isChecked(),
        )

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
