"""Dialog for assisted live-user resolution."""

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


class AssistedUserResolutionDialog(QDialog):
    search_requested = pyqtSignal(str, str)
    apply_requested = pyqtSignal(str, str)

    def __init__(
        self,
        unresolved_tokens: tuple[str, ...],
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Resolve unresolved users")
        self.resize(900, 520)
        self._tokens = unresolved_tokens
        self._selected_token = unresolved_tokens[0] if unresolved_tokens else ""
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._search = QLineEdit()
        self._token_list = QListWidget()
        for token in unresolved_tokens:
            self._token_list.addItem(token)
        if unresolved_tokens:
            self._token_list.setCurrentRow(0)
        self._token_list.currentTextChanged.connect(self._token_changed)
        self._search.setPlaceholderText("Search live users…")
        self._search_button = QPushButton("Search")
        self._search_button.clicked.connect(self._emit_search)
        self._candidates = QListWidget()
        self._use_selected = QPushButton("Use selected user")
        self._use_selected.setEnabled(False)
        self._use_selected.clicked.connect(self._emit_apply)
        self._skip = QPushButton("Skip")
        self._skip.clicked.connect(self._skip_current)
        self._close = QPushButton("Close")
        self._close.clicked.connect(self.reject)
        self._candidates.itemSelectionChanged.connect(self._selection_changed)
        left = QVBoxLayout()
        left.addWidget(QLabel("Unresolved inputs"))
        left.addWidget(self._token_list, 1)
        right = QVBoxLayout()
        right.addWidget(QLabel("Suggested live users"))
        search_row = QHBoxLayout()
        search_row.addWidget(self._search, 1)
        search_row.addWidget(self._search_button)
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
        if self._selected_token:
            self._search.setText(self._selected_token)

    def current_input_token(self) -> str:
        return self._selected_token

    def set_search_busy(self, busy: bool) -> None:
        self._search_button.setEnabled(not busy)
        self._candidates.setEnabled(not busy)
        self._token_list.setEnabled(not busy)

    def set_status(self, message: str) -> None:
        self._status.setText(message)

    def set_candidates(
        self,
        input_token: str,
        candidates: tuple[AssistedUserCandidate, ...],
        *,
        search_text: str | None = None,
    ) -> None:
        if input_token != self._selected_token:
            return
        if search_text is not None:
            current_query = self._search.text().strip()
            if current_query != search_text.strip():
                return
        self._candidates.clear()
        for candidate in candidates:
            label = _format_candidate(candidate)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, candidate.object_id)
            self._candidates.addItem(item)
        if candidates:
            self._candidates.setCurrentRow(0)
        self._selection_changed()

    def mark_token_resolved(self, input_token: str) -> None:
        for row in range(self._token_list.count()):
            item = self._token_list.item(row)
            if item.text() == input_token:
                item.setText(f"{input_token} (resolved)")
                break
        self._advance_token()

    def _token_changed(self, token: str) -> None:
        if token.endswith(" (resolved)"):
            token = token.replace(" (resolved)", "")
        self._selected_token = token
        self._search.setText(token)
        self._candidates.clear()
        self._selection_changed()
        self.search_requested.emit(token, self._search.text().strip() or token)

    def _emit_search(self) -> None:
        query = self._search.text().strip() or self._selected_token
        self.search_requested.emit(self._selected_token, query)

    def _emit_apply(self) -> None:
        item = self._candidates.currentItem()
        if item is None:
            return
        object_id = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(object_id, str) and object_id:
            self.apply_requested.emit(self._selected_token, object_id)

    def _skip_current(self) -> None:
        self._advance_token()

    def _advance_token(self) -> None:
        for row in range(self._token_list.count()):
            item = self._token_list.item(row)
            if not item.text().endswith("(resolved)") and row > self._token_list.currentRow():
                self._token_list.setCurrentRow(row)
                return
        for row in range(self._token_list.count()):
            item = self._token_list.item(row)
            if not item.text().endswith("(resolved)"):
                self._token_list.setCurrentRow(row)
                return

    def _selection_changed(self) -> None:
        self._use_selected.setEnabled(self._candidates.currentItem() is not None)


def format_assisted_user_candidate(candidate: AssistedUserCandidate) -> str:
    """Single-line-block label for assisted candidate lists."""
    return _format_candidate(candidate)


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
