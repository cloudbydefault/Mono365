"""Reusable target basket and pasted-user targeting UI."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.current_data.users import CurrentUserRepository
from mono365.graph.models import LiveTargetResolution, ResolutionStatus
from mono365.targets.models import TargetIdentity
from mono365.targets.paste import PasteResolution, resolve_pasted_users
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.graph_state import GraphStateController


class TargetBasketDialog(QDialog):
    """Compact review surface for session target selection."""

    def __init__(
        self,
        store: TargetSelectionStore,
        parent: QWidget | None = None,
        graph: GraphStateController | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._graph = graph
        self._resolutions: dict[tuple[object, str], LiveTargetResolution] = {}
        self._targets: tuple[TargetIdentity, ...] = ()
        self.setWindowTitle("Targets")
        self.resize(660, 420)

        heading = QLabel("Selected targets")
        heading.setObjectName("PageTitle")
        self.summary = QLabel()
        self.summary.setObjectName("Muted")
        self.list_widget = QListWidget()
        self.remove_button = QPushButton("Remove")
        self.validate_button = QPushButton("Validate live")
        self.validate_button.setObjectName("PrimaryAction")
        self.validate_button.setEnabled(graph is not None)
        clear_button = QPushButton("Clear All")
        close_button = QPushButton("Close")

        actions = QHBoxLayout()
        actions.addWidget(self.remove_button)
        actions.addWidget(clear_button)
        actions.addWidget(self.validate_button)
        actions.addStretch()
        actions.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(self.summary)
        layout.addWidget(self.list_widget, 1)
        layout.addLayout(actions)

        self.remove_button.clicked.connect(self._remove_current)
        self.validate_button.clicked.connect(self._validate_live)
        clear_button.clicked.connect(store.clear)
        close_button.clicked.connect(self.accept)
        self._unsubscribe_targets = store.subscribe(self._selection_changed)
        self._unsubscribe_resolutions = None
        if graph is not None:
            self._unsubscribe_resolutions = (
                graph.service.resolutions.subscribe(self._resolution_changed)
            )
            graph.operation_started.connect(self._operation_started)
            graph.operation_failed.connect(self._operation_failed)
            graph.validation_completed.connect(self._validation_completed)
        self.finished.connect(self._cleanup)

    def _selection_changed(self, targets: tuple[TargetIdentity, ...]) -> None:
        self._targets = targets
        self.summary.setText(
            f"{len(targets)} target{'s' if len(targets) != 1 else ''} · "
            "snapshot context only"
        )
        self.list_widget.clear()
        for target in targets:
            resolution = self._resolutions.get(target.selection_key)
            validation = (
                _resolution_text(resolution)
                if resolution is not None
                else "Not validated"
            )
            item = QListWidgetItem(
                f"{target.display_label}\n"
                f"{target.target_type.value.title()} · {target.primary_identifier} · "
                f"{target.source_family}\n{validation}"
            )
            item.setData(Qt.ItemDataRole.UserRole, target)
            self.list_widget.addItem(item)

    def _remove_current(self, _checked: bool = False) -> None:
        item = self.list_widget.currentItem()
        if item is not None:
            target = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(target, TargetIdentity):
                self._store.remove(target)

    def _validate_live(self, _checked: bool = False) -> None:
        if self._graph is not None and self._targets:
            self._graph.validate_targets(self._targets)

    def _resolution_changed(
        self,
        resolutions: tuple[LiveTargetResolution, ...],
    ) -> None:
        self._resolutions = {
            resolution.target.selection_key: resolution
            for resolution in resolutions
        }
        self._selection_changed(self._targets)

    def _operation_started(self, operation: str) -> None:
        if operation == "validate":
            self.validate_button.setEnabled(False)
            self.validate_button.setText("Validating…")

    def _operation_failed(self, operation: str, message: str) -> None:
        if operation == "validate":
            self.validate_button.setEnabled(True)
            self.validate_button.setText("Validate live")
            self.summary.setText(message)

    def _validation_completed(self, _results: object) -> None:
        self.validate_button.setEnabled(True)
        self.validate_button.setText("Validate live")

    def _cleanup(self, _result: int) -> None:
        self._unsubscribe_targets()
        if self._unsubscribe_resolutions is not None:
            self._unsubscribe_resolutions()
        if self._graph is not None:
            for signal, slot in (
                (self._graph.operation_started, self._operation_started),
                (self._graph.operation_failed, self._operation_failed),
                (self._graph.validation_completed, self._validation_completed),
            ):
                try:
                    signal.disconnect(slot)
                except TypeError:
                    pass


def _resolution_text(resolution: LiveTargetResolution) -> str:
    labels = {
        ResolutionStatus.VERIFIED: "✓ Verified",
        ResolutionStatus.VERIFIED_CHANGED: "⚠ Snapshot changed",
        ResolutionStatus.PARTIALLY_VERIFIED: "⚠ Partially verified",
        ResolutionStatus.NOT_FOUND: "✕ Not found",
        ResolutionStatus.AMBIGUOUS: "✕ Ambiguous",
        ResolutionStatus.CONFLICT: "✕ Identity conflict",
        ResolutionStatus.INSUFFICIENT_IDENTITY: "⚠ Insufficient identity",
        ResolutionStatus.PERMISSION_MISSING: "⚠ Permission missing",
        ResolutionStatus.NOT_CONNECTED: "Not connected",
        ResolutionStatus.ERROR: "✕ Validation error",
        ResolutionStatus.UNRESOLVED: "Not validated",
    }
    return (
        f"{labels[resolution.status]} · "
        f"Validated {resolution.resolved_at:%H:%M}"
    )


class PasteUsersDialog(QDialog):
    """Resolve pasted UPN/email values against current user context."""

    def __init__(
        self,
        repository: CurrentUserRepository,
        store: TargetSelectionStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repository = repository
        self._store = store
        self._resolution: PasteResolution | None = None
        self.setWindowTitle("Paste user targets")
        self.resize(700, 560)

        heading = QLabel("Paste UPNs or email addresses")
        heading.setObjectName("PageTitle")
        hint = QLabel(
            "Use one value per line, or separate values with commas, semicolons, or tabs."
        )
        hint.setObjectName("Muted")
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("alex@contoso.com\njamie@contoso.com")
        resolve_button = QPushButton("Resolve")
        self.summary = QLabel("No values resolved.")
        self.summary.setObjectName("Muted")
        self.results = QListWidget()
        self.add_button = QPushButton("Add resolved targets")
        self.add_button.setEnabled(False)
        close_button = QPushButton("Close")

        actions = QHBoxLayout()
        actions.addWidget(resolve_button)
        actions.addStretch()
        actions.addWidget(self.add_button)
        actions.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(hint)
        layout.addWidget(self.input, 1)
        layout.addLayout(actions)
        layout.addWidget(self.summary)
        layout.addWidget(self.results, 1)

        resolve_button.clicked.connect(self._resolve)
        self.add_button.clicked.connect(self._add_resolved)
        close_button.clicked.connect(self.accept)

    def _resolve(self, _checked: bool = False) -> None:
        resolution = resolve_pasted_users(
            self.input.toPlainText(),
            self._repository,
        )
        self._resolution = resolution
        self.results.clear()
        for item in resolution.items:
            if item.user is None:
                text = f"{item.input_value}    Unresolved"
            else:
                text = f"{item.input_value}    Resolved → {item.user.label}"
            self.results.addItem(text)
        self.summary.setText(
            f"Resolved {len(resolution.resolved_items)} · "
            f"Duplicates {resolution.duplicate_count} · "
            f"Unresolved {len(resolution.unresolved_items)}"
        )
        self.add_button.setEnabled(bool(resolution.resolved_items))

    def _add_resolved(self, _checked: bool = False) -> None:
        if self._resolution is not None:
            self._store.add_many(self._resolution.targets)
            self.accept()
