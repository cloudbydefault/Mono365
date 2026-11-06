"""Current snapshot identity inventory and Selected/Paste targeting."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.definitions import (
    ACTION_CREATE_TAP,
    ACTION_DELETE_USERS,
    ACTION_DISABLE_USERS,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
)

from mono365.current_data.models import UserSummary
from mono365.current_data.users import CurrentUserRepository
from mono365.graph.models import LiveTargetResolution, LiveUser
from mono365.graph.store import LiveResolutionStore
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.graph_state import GraphStateController
from mono365.ui.targets import PasteUsersDialog, TargetBasketDialog
from mono365.ui.table_column_layout import attach_table_column_layout, uniform_data_columns
from mono365.ui.widgets import PageHeader


class IdentitiesView(QWidget):
    action_requested = pyqtSignal(str)

    def __init__(
        self,
        controller: CurrentDataController,
        targets: TargetSelectionStore,
        resolutions: LiveResolutionStore | None = None,
        graph: GraphStateController | None = None,
    ) -> None:
        super().__init__()
        self._controller = controller
        self._targets = targets
        self._graph = graph
        self._repository: CurrentUserRepository | None = None
        self._visible_users: tuple[UserSummary, ...] = ()
        self._resolutions: dict[tuple[object, str], LiveTargetResolution] = {}

        heading = PageHeader(
            "Identity",
            "Snapshot inventory is optional context. Live Microsoft Graph is the "
            "source of truth for actions.",
        )
        actions_label = QLabel("Operations")
        actions_label.setObjectName("SectionTitle")
        actions = QGridLayout()
        actions.addWidget(
            self._action_button("Offboard users", action_id=ACTION_OFFBOARD_USERS),
            0,
            0,
        )
        actions.addWidget(
            self._action_button(
                "Revoke user sessions",
                action_id=ACTION_REVOKE_SESSIONS,
            ),
            0,
            1,
        )
        actions.addWidget(
            self._action_button(
                "Disable users",
                action_id=ACTION_DISABLE_USERS,
            ),
            0,
            2,
        )
        actions.addWidget(
            self._action_button("Delete users", action_id=ACTION_DELETE_USERS),
            1,
            0,
        )
        actions.addWidget(
            self._action_button(
                "Reset passwords",
                action_id=ACTION_RESET_PASSWORD,
            ),
            1,
            1,
        )
        actions.addWidget(
            self._action_button(
                "Temporary Access Pass",
                action_id=ACTION_CREATE_TAP,
            ),
            1,
            2,
        )
        actions.addWidget(
            self._action_button(
                "Revoke Temporary Access Pass",
                action_id="tools.revoke_tap",
            ),
            2,
            0,
        )
        inventory = QLabel("Snapshot inventory (optional context)")
        inventory.setObjectName("Muted")
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search users by name, UPN, email, or ID…")
        self.selected_button = QPushButton("Selected: 0")
        paste_button = QPushButton("Paste UPNs to Targets")
        refresh_button = QPushButton("Refresh")
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.search_input, 1)
        toolbar.addWidget(self.selected_button)
        toolbar.addWidget(paste_button)
        toolbar.addWidget(refresh_button)

        self.status = QLabel("Load current identity snapshot to begin.")
        self.status.setObjectName("Muted")
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ("Name", "UPN", "Enabled", "Type", "Department", "Last activity", "Snapshot")
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        attach_table_column_layout(
            self.table,
            settings_key="views.identities.inventory",
            columns=uniform_data_columns(7, default_width=120),
        )

        self.details = QLabel("Select a user to inspect snapshot context.")
        self.details.setObjectName("Muted")
        self.details.setWordWrap(True)
        details_panel = QFrame()
        details_panel.setObjectName("Panel")
        details_layout = QVBoxLayout(details_panel)
        details_layout.setContentsMargins(14, 12, 14, 12)
        details_layout.addWidget(self.details)
        details_layout.addStretch()
        splitter = QSplitter()
        splitter.addWidget(self.table)
        splitter.addWidget(details_panel)
        splitter.setSizes((760, 280))
        details_panel.setMinimumWidth(240)

        add_button = QPushButton("Add selected rows to Targets")
        add_button.setObjectName("PrimaryAction")
        footer = QHBoxLayout()
        footer.addWidget(add_button)
        footer.addStretch()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(heading)
        layout.addWidget(actions_label)
        layout.addLayout(actions)
        layout.addWidget(inventory)
        layout.addLayout(toolbar)
        layout.addWidget(self.status)
        layout.addWidget(splitter, 1)
        layout.addLayout(footer)

        self.search_input.textChanged.connect(self._filter)
        self.table.itemSelectionChanged.connect(self._show_details)
        add_button.clicked.connect(self._add_selected)
        self.selected_button.clicked.connect(self._open_targets)
        paste_button.clicked.connect(self._open_paste)
        refresh_button.clicked.connect(controller.load_users)
        controller.users_loaded.connect(self.set_repository)
        controller.loading_started.connect(self._loading_started)
        controller.loading_failed.connect(self._loading_failed)
        targets.subscribe(self._targets_changed)
        if resolutions is not None:
            resolutions.subscribe(self._resolutions_changed)

    def set_repository(self, repository: CurrentUserRepository) -> None:
        self._repository = repository
        self._filter()

    def _filter(self, _text: str = "") -> None:
        if self._repository is None:
            return
        outcome = self._repository.search_result(self.search_input.text())
        self._visible_users = outcome.users
        if outcome.multi_search:
            self.status.setText(
                f"Multi-search · {outcome.term_count} terms · "
                f"{len(outcome.users)} matching users"
            )
        else:
            self.status.setText(f"{len(outcome.users)} matching users")
        self.table.setRowCount(len(self._visible_users))
        for row, user in enumerate(self._visible_users):
            values = (
                user.display_name or "—",
                user.upn or user.mail or "—",
                _enabled_text(user.account_enabled),
                user.user_type or "—",
                user.department or "—",
                user.last_activity or "—",
                user.provenance.captured_at.strftime("%Y-%m-%d %H:%M"),
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))

    def _show_details(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if len(rows) != 1:
            self.details.setText(
                f"{len(rows)} rows selected." if rows else "Select a user to inspect snapshot context."
            )
            return
        user = self._visible_users[rows[0]]
        resolution = None
        try:
            target = TargetIdentity.from_user(user)
            resolution = self._resolutions.get(target.selection_key)
        except ValueError:
            pass
        live_text = "<br><br><b>LIVE MICROSOFT GRAPH</b><br>"
        if resolution is None:
            live_text += "Not validated"
        else:
            live = (
                resolution.evidence.get("user")
                if resolution.evidence is not None
                else None
            )
            live_text += (
                f"{resolution.status.value.replace('_', ' ').title()}<br>"
                f"Validated: {resolution.resolved_at:%Y-%m-%d %H:%M}<br>"
            )
            if isinstance(live, LiveUser):
                live_text += (
                    f"Live UPN: {live.user_principal_name or 'Unavailable'}<br>"
                    f"Live account enabled: "
                    f"{live.account_enabled if live.account_enabled is not None else 'Unavailable'}<br>"
                    f"Live user type: {live.user_type or 'Unavailable'}<br>"
                )
            live_text += "<br>".join(check.message for check in resolution.checks)
        self.details.setText(
            f"<b>{user.label}</b><br><br>"
            f"UPN: {user.upn or 'Unavailable'}<br>"
            f"Object ID: {user.object_id or 'Unavailable'}<br>"
            f"Type: {user.user_type or 'Unavailable'}<br>"
            f"Department: {user.department or 'Unavailable'}<br>"
            f"Job title: {user.job_title or 'Unavailable'}<br>"
            f"Manager: {user.manager or 'Unavailable'}<br><br>"
            f"Source: {user.provenance.family}<br>"
            f"Snapshot: {user.provenance.snapshot_path.name}<br>"
            f"Captured: {user.provenance.captured_at:%Y-%m-%d %H:%M}"
            f"{live_text}"
        )

    def _add_selected(self, _checked: bool = False) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        targets: list[TargetIdentity] = []
        for row in rows:
            try:
                targets.append(TargetIdentity.from_user(self._visible_users[row]))
            except ValueError:
                continue
        self._targets.add_many(targets)

    def _open_targets(self, _checked: bool = False) -> None:
        TargetBasketDialog(self._targets, self, graph=self._graph).exec()

    def _open_paste(self, _checked: bool = False) -> None:
        if self._repository is None:
            self.status.setText("No current user snapshot is loaded.")
            return
        PasteUsersDialog(self._repository, self._targets, self).exec()

    def _targets_changed(self, targets: tuple[TargetIdentity, ...]) -> None:
        self.selected_button.setText(f"Selected: {len(targets)}")

    def _resolutions_changed(
        self,
        resolutions: tuple[LiveTargetResolution, ...],
    ) -> None:
        self._resolutions = {
            resolution.target.selection_key: resolution
            for resolution in resolutions
        }
        self._show_details()

    def _loading_started(self, operation: str) -> None:
        if operation == "users":
            self.status.setText("Loading current identity snapshot…")

    def _loading_failed(self, operation: str, message: str) -> None:
        if operation == "users":
            self.status.setText(f"Identity data unavailable: {message}")

    def _action_button(
        self,
        label: str,
        *,
        action_id: str | None = None,
        enabled: bool = True,
    ) -> QPushButton:
        button = QPushButton(label)
        if action_id in {ACTION_OFFBOARD_USERS, ACTION_DELETE_USERS}:
            button.setObjectName("DestructiveAction")
        if action_id is None:
            button.setEnabled(False)
            button.setToolTip("Coming in a later release")
        else:
            button.setEnabled(enabled)
            button.clicked.connect(
                lambda _checked=False, action=action_id: self.action_requested.emit(action)
            )
        return button


def _enabled_text(value: bool | None) -> str:
    if value is None:
        return "—"
    return "Yes" if value else "No"
