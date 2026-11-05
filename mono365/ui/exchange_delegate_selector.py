"""Live Exchange ANR search and optional Graph bulk paste for delegates."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.exchange.models import ExchangeDelegateSearchResult
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.targets.models import TargetIdentity, TargetType, UserIdentityHints
from mono365.ui.bulk_delegate_resolver import BulkDelegateResolverDialog
from mono365.ui.bulk_user_selector import BulkUserSelectorWidget
from mono365.ui.exchange_delegate_search_state import (
    LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS,
    LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS,
    ExchangeDelegateSearchController,
    ExchangeDelegateSearchPayload,
)
from mono365.ui.upn_resolver_state import UpnResolverController

_USER_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_SOURCE_FAMILY = "exchange.shared_mailbox_permissions"
_USER_MAILBOX = "usermailbox"

DELEGATE_MODE_SEARCH = 0
DELEGATE_MODE_PASTE = 1


def delegate_result_selectable(result: ExchangeDelegateSearchResult) -> bool:
    if not (result.exchange_identity or "").strip():
        return False
    if not (result.display_name or "").strip():
        return False
    if not (result.primary_smtp_address or "").strip() and not (
        result.user_principal_name or ""
    ).strip():
        return False
    if not (result.external_directory_object_id or "").strip():
        return False
    if (result.recipient_type_details or "").strip().casefold() != _USER_MAILBOX:
        return False
    if result.account_enabled is False:
        return False
    return True


def target_identity_from_delegate(
    result: ExchangeDelegateSearchResult,
) -> TargetIdentity:
    object_id = (result.external_directory_object_id or "").strip()
    if not object_id:
        raise ValueError("Delegate is missing ExternalDirectoryObjectId")
    primary = result.user_principal_name or result.primary_smtp_address or object_id
    return TargetIdentity(
        target_type=TargetType.USER,
        stable_identifier=object_id,
        display_label=result.display_name or primary,
        primary_identifier=primary,
        source_family=_SOURCE_FAMILY,
        source_snapshot=Path("/"),
        captured_at=datetime.now(timezone.utc),
        user_hints=UserIdentityHints(
            object_id=object_id,
            upn=result.user_principal_name,
            mail=result.primary_smtp_address,
            display_name=result.display_name,
            account_enabled=result.account_enabled,
            user_type=result.user_type,
        ),
    )


class ExchangeDelegateSelectorWidget(QWidget):
    selection_changed = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._search_controller: ExchangeDelegateSearchController | None = None
        self._bulk_selector = BulkUserSelectorWidget()

        self._graph_connected = False
        self._users_read = False
        self._graph_generation: int | None = None
        self._graph_tenant_id: str | None = None
        self._exchange_connected = False
        self._exchange_epoch: int | None = None
        self._tenant_id: str | None = None

        self._bulk_resolver: UpnResolverController | None = None
        self._paste_dialog: BulkDelegateResolverDialog | None = None
        self._paste_identities: dict[str, TargetIdentity] = {}
        self._open_paste_exec = True

        self._selected_order: list[str] = []
        self._selected_users: dict[str, ExchangeDelegateSearchResult] = {}
        self._last_candidates: dict[str, ExchangeDelegateSearchResult] = {}
        self._populating_table = False

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search by name, alias, UPN or email…")
        self._search.textChanged.connect(self._on_query_edited)
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.timeout.connect(self._flush_search)

        self._status = QLabel("Connect Exchange Online to search users.")
        self._status.setObjectName("Muted")
        self._status.setWordWrap(True)

        self._results_table = QTableWidget(0, 5)
        self._results_table.setHorizontalHeaderLabels(
            ["Select", "User", "SMTP", "Account", "Type"]
        )
        self._results_table.itemChanged.connect(self._on_result_item_changed)
        attach_table_column_layout(
            self._results_table,
            settings_key="widgets.exchange_delegate_selector.results",
            columns=(
                checkbox_column(),
                TableColumnSpec(default_width=180),
                TableColumnSpec(default_width=200),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=72),
            ),
        )

        self._selected_summary = QLabel("0 selected")
        self._selected_list = QListWidget()
        self._selected_list.setMaximumHeight(110)
        self._remove_selected = QPushButton("Remove selected")
        self._remove_selected.clicked.connect(self._remove_selected_delegates)
        selected_row = QHBoxLayout()
        selected_row.addWidget(self._selected_summary, 1)
        selected_row.addWidget(self._remove_selected)
        self._selected_detail = QLabel("")
        self._selected_detail.setObjectName("Muted")
        self._selected_detail.setWordWrap(True)
        self._selected_detail.hide()

        self._paste_toggle = QPushButton("Paste multiple users…")
        self._paste_toggle.clicked.connect(self.show_paste_mode)
        self._bulk_unavailable = QLabel(
            "Bulk Graph resolution requires User.Read.All."
        )
        self._bulk_unavailable.setObjectName("Muted")
        self._bulk_unavailable.setWordWrap(True)
        self._bulk_unavailable.hide()

        search_page = QWidget()
        search_layout = QVBoxLayout(search_page)
        search_layout.setContentsMargins(0, 0, 0, 0)
        search_layout.addWidget(self._search)
        search_layout.addWidget(self._status)
        search_layout.addWidget(self._results_table, 1)
        search_layout.addWidget(self._paste_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        self._paste_back = QPushButton("← Search")
        self._paste_back.hide()
        paste_page = QWidget()
        paste_layout = QVBoxLayout(paste_page)
        paste_layout.setContentsMargins(0, 0, 0, 0)
        paste_layout.addWidget(self._bulk_selector)
        self._bulk_container = paste_page
        paste_page.hide()

        self._mode_stack = QStackedWidget()
        self._mode_stack.addWidget(search_page)
        self._mode_stack.addWidget(paste_page)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._mode_stack, 1)
        layout.addLayout(selected_row)
        layout.addWidget(self._selected_list)
        layout.addWidget(self._selected_detail)
        layout.addWidget(self._bulk_unavailable)

        self._bulk_selector.selection_changed.connect(self._on_bulk_selection_changed)
        self._bulk_selector.cleared.connect(self._on_bulk_selection_changed)
        self._update_search_enabled()
        self._update_bulk_availability()
        self._refresh_selected_summary()

    @property
    def delegate_mode(self) -> int:
        if self._paste_dialog is not None and self._paste_dialog.isVisible():
            return DELEGATE_MODE_PASTE
        return DELEGATE_MODE_SEARCH

    @property
    def _bulk_visible(self) -> bool:
        return self.delegate_mode == DELEGATE_MODE_PASTE

    def bind_services(
        self,
        search_controller: ExchangeDelegateSearchController,
        bulk_resolver: UpnResolverController,
    ) -> None:
        self._search_controller = search_controller
        self._bulk_resolver = bulk_resolver
        search_controller.search_completed.connect(self._search_completed)
        search_controller.search_failed.connect(self._search_failed)
        self._bulk_selector.bind_controller(bulk_resolver)
        self._bulk_selector.set_table_expanded(True)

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
        self._graph_generation = graph_generation
        self._graph_tenant_id = tenant_id
        self._bulk_selector.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=graph_generation,
            tenant_id=tenant_id,
        )
        if not users_read or not connected:
            self._bulk_selector.clear_all()
            self._paste_identities.clear()
            self.show_search_mode()
        self._update_bulk_availability()
        self._refresh_status_hint()
        self.selection_changed.emit()

    def set_exchange_policy(
        self,
        *,
        connected: bool,
        tenant_id: str | None,
        exchange_epoch: int,
    ) -> None:
        previous_connected = self._exchange_connected
        previous_tenant = self._tenant_id
        previous_epoch = self._exchange_epoch
        self._exchange_connected = connected
        self._tenant_id = tenant_id
        self._exchange_epoch = exchange_epoch
        tenant_changed = (
            tenant_id
            and previous_tenant
            and tenant_id.casefold() != previous_tenant.casefold()
        )
        epoch_changed = previous_epoch is not None and previous_epoch != exchange_epoch
        if (
            not connected
            or previous_connected != connected
            or tenant_changed
            or epoch_changed
        ):
            self._clear_live_selection()
            self._results_table.setRowCount(0)
            self._search.clear()
            if self._search_controller is not None:
                self._search_controller.invalidate_pending()
            self.show_search_mode()
        self._update_search_enabled()
        self._refresh_status_hint()
        self.selection_changed.emit()

    def on_page_hidden(self) -> None:
        self._search_debounce.stop()
        if self._search_controller is not None:
            self._search_controller.invalidate_pending()

    def show_search_mode(self) -> None:
        self._mode_stack.setCurrentIndex(DELEGATE_MODE_SEARCH)
        if self._paste_dialog is not None:
            self._paste_dialog.hide()

    def create_paste_dialog(self) -> BulkDelegateResolverDialog | None:
        if not self._paste_available() or self._bulk_resolver is None:
            return None
        dialog = BulkDelegateResolverDialog(parent=self.window())
        dialog.bind_controller(self._bulk_resolver)
        dialog.set_graph_policy(
            connected=self._graph_connected,
            users_read=self._users_read,
            graph_generation=self._graph_generation or 0,
            tenant_id=self._graph_tenant_id,
        )
        return dialog

    def show_paste_mode(self) -> None:
        dialog = self.create_paste_dialog()
        if dialog is None:
            return
        self._paste_dialog = dialog
        if not self._open_paste_exec:
            dialog.show()
            return
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        if accepted:
            self.apply_paste_identities(dialog.selected_identities())
        dialog.deleteLater()
        self._paste_dialog = None

    def apply_paste_identities(
        self, identities: tuple[TargetIdentity, ...]
    ) -> None:
        for identity in identities:
            key = identity.stable_identifier.casefold()
            if not key:
                continue
            self._paste_identities[key] = identity
        self._refresh_selected_summary()
        self.selection_changed.emit()

    def clear_all(self) -> None:
        self._search_debounce.stop()
        if self._search_controller is not None:
            self._search_controller.invalidate_pending()
        self._clear_live_selection()
        self._search.clear()
        self._results_table.setRowCount(0)
        self._bulk_selector.clear_all()
        self._paste_identities.clear()
        self.show_search_mode()
        self._refresh_status_hint()
        self.selection_changed.emit()

    def has_confirmed_delegates(self) -> bool:
        return len(self.build_target_identities()) > 0

    def build_target_identities(self) -> tuple[TargetIdentity, ...]:
        identities: list[TargetIdentity] = []
        seen: set[str] = set()
        for object_id in self._selected_order:
            result = self._selected_users.get(object_id)
            if result is None or not delegate_result_selectable(result):
                continue
            key = object_id.casefold()
            if key in seen:
                continue
            seen.add(key)
            identities.append(target_identity_from_delegate(result))
        if self._users_read:
            for identity in self._bulk_selector.build_target_identities():
                key = identity.stable_identifier.casefold()
                if key in seen:
                    continue
                seen.add(key)
                identities.append(identity)
            for identity in self._paste_identities.values():
                key = identity.stable_identifier.casefold()
                if key in seen:
                    continue
                seen.add(key)
                identities.append(identity)
        return tuple(identities)

    def _clear_live_selection(self) -> None:
        self._selected_order.clear()
        self._selected_users.clear()
        self._refresh_selected_summary()

    def _on_query_edited(self, _text: str) -> None:
        self._search_debounce.stop()
        query = self._search.text().strip()
        if not query:
            self._results_table.setRowCount(0)
            self._refresh_status_hint()
            return
        if len(query) < LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS:
            self._results_table.setRowCount(0)
            self._status.setText("Enter at least 2 characters.")
            return
        if not self._search_enabled():
            return
        self._status.setText("Searching…")
        self._search_debounce.start(LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS)

    def _flush_search(self) -> None:
        if self._search_controller is None:
            return
        query = self._search.text().strip()
        if len(query) < LIVE_EXCHANGE_DELEGATE_SEARCH_MIN_CHARS:
            return
        try:
            self._search_controller.search_users(query)
        except ValueError as error:
            self._status.setText(str(error))

    def _search_completed(self, payload: object) -> None:
        if not isinstance(payload, ExchangeDelegateSearchPayload):
            return
        current = self._search.text().strip().casefold()
        if payload.query.strip().casefold() != current:
            return
        if payload.exchange_epoch != self._exchange_epoch:
            return
        if self._tenant_id and payload.tenant_id.casefold() != self._tenant_id.casefold():
            return
        if not self._exchange_connected:
            return
        self._populate_results(payload.candidates)
        count = len(payload.candidates)
        self._status.setText(self._result_status(count))

    def _search_failed(self, message: str) -> None:
        self._status.setText(message)

    def _populate_results(
        self, candidates: tuple[ExchangeDelegateSearchResult, ...]
    ) -> None:
        visible = tuple(
            candidate
            for candidate in candidates
            if (candidate.recipient_type_details or "").casefold() == _USER_MAILBOX
        )
        self._last_candidates = {
            (candidate.external_directory_object_id or candidate.exchange_identity): candidate
            for candidate in visible
        }
        self._populating_table = True
        self._results_table.setRowCount(len(visible))
        for row, result in enumerate(visible):
            selectable = delegate_result_selectable(result)
            object_id = result.external_directory_object_id or result.exchange_identity
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsUserCheckable
            if selectable:
                flags |= Qt.ItemFlag.ItemIsEnabled
            check.setFlags(flags)
            checked = selectable and object_id in self._selected_order
            check.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            check.setData(_USER_ID_ROLE, object_id)
            self._results_table.setItem(row, 0, check)
            smtp_upn = (
                result.primary_smtp_address
                or result.user_principal_name
                or "—"
            )
            if result.account_enabled is False:
                account = "Disabled"
            elif result.account_enabled is True:
                account = "Enabled"
            else:
                account = "Unknown"
            values = (
                result.display_name or "—",
                smtp_upn,
                account,
                result.recipient_type_details or "—",
            )
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setData(_USER_ID_ROLE, object_id)
                if not selectable:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                self._results_table.setItem(row, column, item)
        self._populating_table = False

    def _on_result_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_table or item.column() != 0:
            return
        object_id = item.data(_USER_ID_ROLE)
        if not isinstance(object_id, str):
            return
        result = self._last_candidates.get(object_id) or self._selected_users.get(
            object_id
        )
        if item.checkState() is Qt.CheckState.Checked:
            if result is None or not delegate_result_selectable(result):
                item.setCheckState(Qt.CheckState.Unchecked)
                return
            if object_id not in self._selected_order:
                self._selected_order.append(object_id)
                self._selected_users[object_id] = result
        else:
            if object_id in self._selected_order:
                self._selected_order.remove(object_id)
            self._selected_users.pop(object_id, None)
        self._refresh_selected_summary()
        self.selection_changed.emit()

    def _on_bulk_selection_changed(self) -> None:
        self._refresh_selected_summary()
        self.selection_changed.emit()

    def _refresh_selected_summary(self) -> None:
        identities = self.build_target_identities()
        total = len(identities)
        self._selected_summary.setText(f"{total} selected")
        self._selected_list.clear()
        lines: list[str] = []
        for identity in identities:
            primary = identity.primary_identifier or "—"
            label = f"{identity.display_label} · {primary}"
            lines.append(label)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, identity.stable_identifier)
            self._selected_list.addItem(item)
        self._selected_detail.setText("\n".join(lines))

    def _remove_selected_delegates(self) -> None:
        items = self._selected_list.selectedItems()
        if not items:
            current = self._selected_list.currentItem()
            if current is not None:
                items = [current]
        for item in items:
            object_id = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(object_id, str):
                continue
            if object_id in self._selected_order:
                self._selected_order.remove(object_id)
            self._selected_users.pop(object_id, None)
            self._paste_identities.pop(object_id.casefold(), None)
        self._refresh_selected_summary()
        if self._results_table.rowCount():
            self._populate_results(tuple(self._last_candidates.values()))
        self.selection_changed.emit()

    def _search_enabled(self) -> bool:
        return self._exchange_connected

    def _update_search_enabled(self) -> None:
        self._search.setEnabled(self._search_enabled())

    def _paste_available(self) -> bool:
        return self._users_read and self._graph_connected

    def _update_bulk_availability(self) -> None:
        available = self._paste_available()
        self._paste_toggle.setVisible(available)
        self._paste_toggle.setEnabled(available)
        self._bulk_unavailable.hide()
        if not available:
            self.show_search_mode()

    def _result_status(self, count: int) -> str:
        found = f"{count} user(s) found."
        if self._users_read:
            return found
        return (
            f"{found} Exchange recipient search available. "
            "Additional Entra validation requires User.Read.All."
        )

    def _refresh_status_hint(self) -> None:
        if not self._exchange_connected:
            self._status.setText("Connect Exchange Online to search users.")
        elif not self._users_read:
            self._status.setText(
                "Enter at least 2 characters. Exchange recipient search available. "
                "Additional Entra validation requires User.Read.All."
            )
        else:
            self._status.setText("Enter at least 2 characters.")
