"""Dedicated bulk Graph resolver dialog for Exchange Permission Studio."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from mono365.targets.models import TargetIdentity
from mono365.ui.bulk_user_selector import BulkUserSelectorWidget
from mono365.ui.upn_resolver_state import UpnResolverController


class BulkDelegateResolverDialog(QDialog):
    def __init__(self, *, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Paste multiple users")
        self.setModal(True)
        self.setMinimumSize(640, 520)
        self.resize(720, 560)
        heading = QLabel("Paste users")
        heading.setObjectName("PageTitle")
        help_text = QLabel(
            "Paste display names, UPNs, emails or object IDs, then resolve. "
            "Apply adds confirmed users to the delegate list."
        )
        help_text.setObjectName("Muted")
        help_text.setWordWrap(True)
        self._selector = BulkUserSelectorWidget()
        self._selector.set_table_expanded(True)
        self._selector._resolve.setText("Resolve")
        self._apply = QPushButton("Apply selected delegates")
        self._apply.setObjectName("PrimaryAction")
        self._apply.setEnabled(False)
        self._apply.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self._selector.selection_changed.connect(self._sync_apply)
        self._selector.cleared.connect(self._sync_apply)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(cancel)
        footer.addWidget(self._apply)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(help_text)
        layout.addWidget(self._selector, 1)
        layout.addLayout(footer)

    def bind_controller(self, controller: UpnResolverController) -> None:
        self._selector.bind_controller(controller)

    def set_graph_policy(
        self,
        *,
        connected: bool,
        users_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        self._selector.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=graph_generation,
            tenant_id=tenant_id,
        )
        self._sync_apply()

    def selected_identities(self) -> tuple[TargetIdentity, ...]:
        return self._selector.build_target_identities()

    def _sync_apply(self) -> None:
        self._apply.setEnabled(self._selector.has_confirmed_selected_users())
