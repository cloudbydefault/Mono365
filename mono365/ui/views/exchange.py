"""Exchange Online administration hub."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.views.shared_mailbox_permissions import SharedMailboxPermissionsView


class ExchangeHubPage(QWidget):
    shared_mailbox_permissions_requested = pyqtSignal()
    distribution_list_permissions_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        title = QLabel("Exchange")
        title.setObjectName("PageTitle")
        description = QLabel(
            "Exchange Online operations that require PowerShell where Microsoft "
            "Graph is not sufficient."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)
        shared_card = self._utility_card(
            "Shared mailbox permissions",
            "Grant or remove Full Access, Send As, and Send on Behalf for "
            "shared mailboxes and user delegates.",
            enabled=True,
            handler=self.shared_mailbox_permissions_requested.emit,
        )
        dl_card = self._utility_card(
            "Distribution List members",
            "Add or remove users as members of Exchange distribution lists and "
            "supported mail-enabled security groups.",
            enabled=True,
            handler=self.distribution_list_permissions_requested.emit,
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(shared_card)
        layout.addWidget(dl_card)
        layout.addStretch()

    def _utility_card(
        self,
        title: str,
        detail: str,
        *,
        enabled: bool,
        handler,
    ) -> QFrame:
        frame = QFrame()
        frame.setObjectName("Panel")
        heading = QLabel(title)
        heading.setObjectName("PanelValue")
        body = QLabel(detail)
        body.setObjectName("Muted")
        body.setWordWrap(True)
        button = QPushButton("Open" if enabled else "Planned")
        button.setEnabled(enabled)
        if handler is not None:
            button.clicked.connect(handler)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(16, 14, 16, 14)
        inner.setSpacing(8)
        inner.addWidget(heading)
        inner.addWidget(body)
        inner.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        return frame


class ExchangeView(QWidget):
    studio_requested = pyqtSignal()
    distribution_list_studio_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._stack = QStackedWidget()
        self._hub = ExchangeHubPage()
        self.shared_mailbox_permissions_view = SharedMailboxPermissionsView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.shared_mailbox_permissions_view)
        self._hub.shared_mailbox_permissions_requested.connect(self.studio_requested.emit)
        self._hub.distribution_list_permissions_requested.connect(
            self.distribution_list_studio_requested.emit
        )
        self.shared_mailbox_permissions_view.back_requested.connect(self._show_hub)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def open_shared_mailbox_permissions(self) -> None:
        self.studio_requested.emit()

    def open_distribution_list_permissions(self) -> None:
        self.distribution_list_studio_requested.emit()

    def _show_hub(self) -> None:
        self._stack.setCurrentWidget(self._hub)
