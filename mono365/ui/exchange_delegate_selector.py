"""Live Graph search and bulk paste for Exchange delegate selection."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.models import LiveUser
from mono365.targets.models import TargetIdentity, TargetType, UserIdentityHints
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


def delegate_user_selectable(user: LiveUser) -> bool:
    if not (user.id or "").strip():
        return False
    if not (user.display_name or "").strip():
        return False
    if not (user.user_principal_name or "").strip() and not (user.mail or "").strip():
        return False
    if user.account_enabled is False:
        return False
    if user.account_enabled is None:
        return False
    return True


def target_identity_from_live_user(user: LiveUser) -> TargetIdentity:
    primary = user.user_principal_name or user.mail or user.id
    return TargetIdentity(
        target_type=TargetType.USER,
        stable_identifier=user.id,
        display_label=user.display_name or primary,
        primary_identifier=primary,
        source_family=_SOURCE_FAMILY,
        source_snapshot=Path("/"),
        captured_at=datetime.now(timezone.utc),
        user_hints=UserIdentityHints(
            object_id=user.id,
            upn=user.user_principal_name,
            mail=user.mail,
            display_name=user.display_name,
            account_enabled=user.account_enabled,
            user_type=user.user_type,
        ),
    )


class ExchangeDelegateSelectorWidget(QWidget):
    selection_changed = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._search_controller: ExchangeDelegateSearchController | None = None
        self._bulk_selector = BulkUserSelectorWidget()
        self._bulk_visible = False

        self._graph_connected = False
        self._users_read = False
        self._graph_generation: int | None = None
        self._tenant_id: str | None = None

        self._selected_order: list[str] = []
        self._selected_users: dict[str, LiveUser] = {}
        self._last_candidates: dict[str, LiveUser] = {}
        self._populating_table = False

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search by display name or UPN…")
        self._search.textChanged.connect(self._on_query_edited)
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.timeout.connect(self._flush_search)

        self._status = QLabel("Enter at least 2 characters.")
        self._status.setObjectName("Muted")
        self._status.setWordWrap(True)

        self._results_table = QTableWidget(0, 6)
        self._results_table.setHorizontalHeaderLabels(
            ["Select", "User", "UPN", "Mail", "Account", "Type"]
        )
        header = self._results_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._results_table.itemChanged.connect(self._on_result_item_changed)

        self._selected_summary = QLabel("Selected delegates: 0")
        self._selected_detail = QLabel("")
        self._selected_detail.setObjectName("Muted")
        self._selected_detail.setWordWrap(True)

        self._paste_toggle = QPushButton("Paste multiple users…")
        self._paste_toggle.clicked.connect(self._toggle_bulk)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Search users"))
        layout.addWidget(self._search)
        layout.addWidget(self._status)
        layout.addWidget(QLabel("Results"))
        layout.addWidget(self._results_table, 1)
        layout.addWidget(self._selected_summary)
        layout.addWidget(self._selected_detail)
        layout.addWidget(self._paste_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        self._bulk_container = QWidget()
        bulk_layout = QVBoxLayout(self._bulk_container)
        bulk_layout.setContentsMargins(0, 8, 0, 0)
        bulk_layout.addWidget(self._bulk_selector)
        self._bulk_container.setVisible(False)
        layout.addWidget(self._bulk_container)

        self._bulk_selector.selection_changed.connect(self._on_bulk_selection_changed)
        self._bulk_selector.cleared.connect(self._on_bulk_selection_changed)
        self._update_search_enabled()
        self._refresh_selected_summary()

    def bind_services(
        self,
        search_controller: ExchangeDelegateSearchController,
        bulk_resolver: UpnResolverController,
    ) -> None:
        self._search_controller = search_controller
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
        previous_generation = self._graph_generation
        previous_tenant = self._tenant_id
        self._graph_connected = connected
        self._users_read = users_read
        self._graph_generation = graph_generation
        self._tenant_id = tenant_id
        self._bulk_selector.set_graph_policy(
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
        generation_changed = (
            previous_generation is not None and previous_generation != graph_generation
        )
        if (
            not connected
            or not users_read
            or generation_changed
            or tenant_changed
        ):
            self._clear_live_selection()
            self._results_table.setRowCount(0)
            self._search.clear()
            if self._search_controller is not None:
                self._search_controller.invalidate_pending()
        self._update_search_enabled()
        self._refresh_status_hint()

    def on_page_hidden(self) -> None:
        self._search_debounce.stop()
        if self._search_controller is not None:
            self._search_controller.invalidate_pending()

    def clear_all(self) -> None:
        self._search_debounce.stop()
        if self._search_controller is not None:
            self._search_controller.invalidate_pending()
        self._clear_live_selection()
        self._search.clear()
        self._results_table.setRowCount(0)
        self._bulk_selector.clear_all()
        self._refresh_status_hint()
        self.selection_changed.emit()

    def has_confirmed_delegates(self) -> bool:
        return len(self.build_target_identities()) > 0

    def build_target_identities(self) -> tuple[TargetIdentity, ...]:
        identities: list[TargetIdentity] = []
        seen: set[str] = set()
        for object_id in self._selected_order:
            user = self._selected_users.get(object_id)
            if user is None or not delegate_user_selectable(user):
                continue
            key = object_id.casefold()
            if key in seen:
                continue
            seen.add(key)
            identities.append(target_identity_from_live_user(user))
        for identity in self._bulk_selector.build_target_identities():
            key = identity.stable_identifier.casefold()
            if key in seen:
                continue
            seen.add(key)
            identities.append(identity)
        return tuple(identities)

    def _toggle_bulk(self) -> None:
        self._bulk_visible = not self._bulk_visible
        self._bulk_container.setVisible(self._bulk_visible)
        self._paste_toggle.setText(
            "Hide paste panel" if self._bulk_visible else "Paste multiple users…"
        )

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
        if payload.graph_generation != self._graph_generation:
            return
        if self._tenant_id and payload.tenant_id.casefold() != self._tenant_id.casefold():
            return
        self._populate_results(payload.candidates)
        count = len(payload.candidates)
        self._status.setText(f"{count} user(s) found.")

    def _search_failed(self, message: str) -> None:
        self._status.setText(message)

    def _populate_results(self, candidates: tuple[LiveUser, ...]) -> None:
        self._last_candidates = {user.id: user for user in candidates}
        self._populating_table = True
        self._results_table.setRowCount(len(candidates))
        for row, user in enumerate(candidates):
            selectable = delegate_user_selectable(user)
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsUserCheckable
            if selectable:
                flags |= Qt.ItemFlag.ItemIsEnabled
            check.setFlags(flags)
            checked = user.id in self._selected_order
            check.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            check.setData(_USER_ID_ROLE, user.id)
            self._results_table.setItem(row, 0, check)
            if user.account_enabled is False:
                account = "Disabled"
            elif user.account_enabled is True:
                account = "Enabled"
            else:
                account = "—"
            values = (
                user.display_name or "—",
                user.user_principal_name or "—",
                user.mail or "—",
                account,
                user.user_type or "—",
            )
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setData(_USER_ID_ROLE, user.id)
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
        user = self._last_candidates.get(object_id) or self._selected_users.get(object_id)
        if item.checkState() is Qt.CheckState.Checked:
            if user is None or not delegate_user_selectable(user):
                item.setCheckState(Qt.CheckState.Unchecked)
                return
            if object_id not in self._selected_order:
                self._selected_order.append(object_id)
                self._selected_users[object_id] = user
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
        total = len(self.build_target_identities())
        self._selected_summary.setText(f"Selected delegates: {total}")
        lines: list[str] = []
        for object_id in self._selected_order:
            user = self._selected_users.get(object_id)
            if user is None:
                continue
            primary = user.user_principal_name or user.mail or "—"
            lines.append(f"{user.display_name or primary} · {primary}")
        for identity in self._bulk_selector.build_target_identities():
            lines.append(f"{identity.display_label} · {identity.primary_identifier}")
        self._selected_detail.setText("\n".join(lines))

    def _search_enabled(self) -> bool:
        return self._graph_connected and self._users_read

    def _update_search_enabled(self) -> None:
        self._search.setEnabled(self._search_enabled())

    def _refresh_status_hint(self) -> None:
        if not self._graph_connected:
            self._status.setText("Connect to Microsoft Graph to search users.")
        elif not self._users_read:
            self._status.setText("User.Read permission is required to search users.")
        else:
            self._status.setText("Enter at least 2 characters.")
