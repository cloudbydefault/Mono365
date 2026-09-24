"""Global search over lazily indexed current users and devices."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.current_data.models import CurrentSearchResult, DeviceSummary, UserSummary
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController


class CurrentDataSearchDialog(QDialog):
    """Search current snapshot entities and add a result to Targets."""

    def __init__(
        self,
        controller: CurrentDataController,
        targets: TargetSelectionStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._targets = targets
        self.setWindowTitle("Search current data")
        self.resize(680, 500)

        heading = QLabel("Search current snapshot context")
        heading.setObjectName("PageTitle")
        self.input = QLineEdit()
        self.input.setPlaceholderText("Name, UPN, serial, device name, or known ID…")
        self.status = QLabel("Results are snapshot context, not live tenant objects.")
        self.status.setObjectName("Muted")
        self.results = QListWidget()
        search_button = QPushButton("Search")
        add_button = QPushButton("Add to Targets")
        close_button = QPushButton("Close")

        actions = QHBoxLayout()
        actions.addWidget(search_button)
        actions.addStretch()
        actions.addWidget(add_button)
        actions.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(self.input)
        layout.addLayout(actions)
        layout.addWidget(self.status)
        layout.addWidget(self.results, 1)

        search_button.clicked.connect(self._search)
        self.input.returnPressed.connect(self._search)
        add_button.clicked.connect(self._add_current)
        close_button.clicked.connect(self.accept)
        controller.search_completed.connect(self._show_results)
        controller.loading_failed.connect(self._loading_failed)

    def open(self) -> None:
        super().open()
        self.input.setFocus()

    def _search(self, _checked: bool = False) -> None:
        self.status.setText("Searching current snapshot indexes…")
        self._controller.search(self.input.text())

    def _show_results(self, results: tuple[CurrentSearchResult, ...]) -> None:
        self.results.clear()
        for result in results:
            item = QListWidgetItem(
                f"{result.label}\n"
                f"{result.kind} · {result.primary_identifier}"
                + (f" · {result.secondary_text}" if result.secondary_text else "")
            )
            item.setData(Qt.ItemDataRole.UserRole, result)
            self.results.addItem(item)
        self.status.setText(
            f"{len(results)} snapshot result{'s' if len(results) != 1 else ''}"
        )

    def _add_current(self, _checked: bool = False) -> None:
        item = self.results.currentItem()
        if item is None:
            return
        result = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(result, CurrentSearchResult):
            return
        entity = result.entity
        try:
            target = (
                TargetIdentity.from_user(entity)
                if isinstance(entity, UserSummary)
                else TargetIdentity.from_device(entity)
            )
        except ValueError:
            self.status.setText("Result has no stable snapshot identifier.")
            return
        self._targets.add(target)
        self.status.setText("Added to Targets.")

    def _loading_failed(self, operation: str, message: str) -> None:
        if operation == "search":
            self.status.setText(f"Search unavailable: {message}")
