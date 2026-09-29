"""Assisted review for unresolved Resolve UPNs rows (row-ID keyed)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.assisted_resolution import AssistedUserCandidate
from mono365.tools.upn_resolver import UpnResolutionRow

_ROW_ID_ROLE = Qt.ItemDataRole.UserRole + 1


class UpnAssistedReviewDialog(QDialog):
    search_requested = pyqtSignal(str, str, str)
    apply_requested = pyqtSignal(str, str)

    def __init__(
        self,
        unresolved_rows: tuple[UpnResolutionRow, ...],
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Review unresolved users")
        self.resize(920, 540)
        self._rows = unresolved_rows
        self._current_row_id = unresolved_rows[0].row_id if unresolved_rows else ""
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._search = QLineEdit()
        self._row_list = QListWidget()
        for row in unresolved_rows:
            item = QListWidgetItem(row.original_input)
            item.setData(_ROW_ID_ROLE, row.row_id)
            item.setToolTip(row.message or "")
            self._row_list.addItem(item)
        if unresolved_rows:
            self._row_list.setCurrentRow(0)
        self._row_list.currentItemChanged.connect(self._row_changed)
        self._search.setPlaceholderText("Search live users…")
        self._search_button = QPushButton("Search")
        self._search_button.clicked.connect(self._emit_search)
        self._live_search = QPushButton("Search live users…")
        self._live_search.clicked.connect(self._emit_search)
        self._candidates = QListWidget()
        self._use_selected = QPushButton("Use selected user")
        self._use_selected.setEnabled(False)
        self._use_selected.clicked.connect(self._emit_apply)
        self._skip = QPushButton("Skip")
        self._skip.clicked.connect(self._skip_current)
        self._close = QPushButton("Close")
        self._close.clicked.connect(self.accept)
        self._candidates.itemSelectionChanged.connect(self._selection_changed)
        left = QVBoxLayout()
        left.addWidget(QLabel("Unresolved inputs"))
        left.addWidget(self._row_list, 1)
        right = QVBoxLayout()
        right.addWidget(QLabel("Suggested live users"))
        search_row = QHBoxLayout()
        search_row.addWidget(self._search, 1)
        search_row.addWidget(self._search_button)
        search_row.addWidget(self._live_search)
        right.addLayout(search_row)
        right.addWidget(self._candidates, 1)
        right.addWidget(self._status)
        buttons = QHBoxLayout()
        buttons.addWidget(self._use_selected)
        buttons.addWidget(self._skip)
        buttons.addStretch()
        buttons.addWidget(self._close)
        right.addLayout(buttons)
        splitter = QSplitter()
        left_widget = QWidget()
        left_widget.setLayout(left)
        right_widget = QWidget()
        right_widget.setLayout(right)
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        if self._current_row_id:
            self._search.setText(self._current_row_text())

    def current_row_id(self) -> str:
        return self._current_row_id

    def current_original_input(self) -> str:
        return self._current_row_text()

    def set_search_busy(self, busy: bool) -> None:
        self._search_button.setEnabled(not busy)
        self._live_search.setEnabled(not busy)
        self._candidates.setEnabled(not busy)
        self._row_list.setEnabled(not busy)

    def set_status(self, message: str) -> None:
        self._status.setText(message)

    def set_candidates(
        self,
        row_id: str,
        candidates: tuple[AssistedUserCandidate, ...],
    ) -> None:
        if row_id != self._current_row_id:
            return
        self._candidates.clear()
        for candidate in candidates:
            item = QListWidgetItem(_format_candidate(candidate))
            item.setData(Qt.ItemDataRole.UserRole, candidate.object_id)
            self._candidates.addItem(item)
        self._use_selected.setEnabled(False)

    def _current_row_text(self) -> str:
        for row in self._rows:
            if row.row_id == self._current_row_id:
                return row.original_input
        return ""

    def _row_changed(self, current: QListWidgetItem | None, _previous) -> None:
        if current is None:
            self._current_row_id = ""
            return
        row_id = current.data(_ROW_ID_ROLE)
        if isinstance(row_id, str):
            self._current_row_id = row_id
            self._search.setText(current.text())
            self._candidates.clear()
            self._use_selected.setEnabled(False)

    def _emit_search(self) -> None:
        if not self._current_row_id:
            return
        text = self._search.text().strip()
        if not text:
            return
        self.search_requested.emit(self._current_row_id, self._current_row_text(), text)

    def _emit_apply(self) -> None:
        item = self._candidates.currentItem()
        if item is None or not self._current_row_id:
            return
        object_id = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(object_id, str) and object_id:
            self.apply_requested.emit(self._current_row_id, object_id)

    def _skip_current(self) -> None:
        row = self._row_list.currentRow()
        if row < 0:
            return
        if row + 1 < self._row_list.count():
            self._row_list.setCurrentRow(row + 1)
        else:
            self.set_status("No more unresolved rows in this review session.")

    def _selection_changed(self) -> None:
        self._use_selected.setEnabled(self._candidates.currentItem() is not None)


def _format_candidate(candidate: AssistedUserCandidate) -> str:
    display = candidate.display_name or "—"
    upn = candidate.user_principal_name or "—"
    member = candidate.user_type or "User"
    enabled = "Enabled" if candidate.account_enabled else "Disabled"
    strength = (
        "Strong match"
        if candidate.strength.value == "strong"
        else "Possible match"
    )
    reasons = " · ".join(candidate.reasons)
    return (
        f"{display}\n{upn}\n{member} · {enabled}\n{strength}\n{reasons}"
    )
