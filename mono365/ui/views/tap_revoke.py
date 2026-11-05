"""Revoke Temporary Access Pass — Tools utility."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.tap_revocation import TapRevokeOutcome, TapRevokeSessionBinding
from mono365.graph.models import LiveUser
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.teams.tap_cleanup_early import TapEarlyCleanupReview
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_message import format_datetime_for_display
from mono365.ui.assisted_user_resolution import format_assisted_user_candidate
from mono365.ui.graph_state import GraphStateController
from mono365.ui.tap_early_cleanup_confirm_dialog import TapEarlyCleanupConfirmDialog
from mono365.ui.tap_early_cleanup_record_picker_dialog import TapEarlyCleanupRecordPickerDialog
from mono365.ui.tap_revoke_confirm_dialog import TapRevokeConfirmDialog
from mono365.actions.tap_early_teams_cleanup import binding_from_record
from mono365.ui.tap_revoke_state import (
    TapEarlyCleanupExecutePayload,
    TapEarlyCleanupReviewPayload,
    TapRevokeConfirmUserPayload,
    TapRevokeController,
    TapRevokeInspectPayload,
    TapRevokeResolvePayload,
    TapRevokeSearchPayload,
)
from mono365.ui.widgets import PageHeader

_CANDIDATES_MAX_HEIGHT = 160


class TapRevokeView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: TapRevokeController | None = None
        self._graph: GraphStateController | None = None
        self._connected = False
        self._tap_readwrite = False
        self._tenant_id: str | None = None
        self._graph_generation: int | None = None
        self._operator_object_id: str | None = None
        self._prepared_user: LiveUser | None = None
        self._user: LiveUser | None = None
        self._method: TapAuthenticationMethod | None = None
        self._verified_upn: str | None = None
        self._binding: TapRevokeSessionBinding | None = None
        self._search_generation = 0
        self._search_tenant_id = ""
        self._pending_inspect_after_resolve = False
        self._early_revoke_user_id: str | None = None
        self._early_revoke_method_id: str | None = None
        self._early_reviews: tuple[TapEarlyCleanupReview, ...] = ()
        self._early_review: TapEarlyCleanupReview | None = None
        self._early_review_session_generation: int | None = None
        self._early_review_pending = False

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        header = PageHeader(
            "Revoke Temporary Access Pass",
            "Find a user by UPN, email, name, or object ID, verify their TAP "
            "metadata, and revoke through Microsoft Graph. Credential values are "
            "never shown or stored.",
            trailing=back,
        )

        self._policy = QLabel()
        self._policy.setObjectName("Muted")
        self._policy.setWordWrap(True)

        lookup_row = QHBoxLayout()
        self._search = QLineEdit()
        self._search.setPlaceholderText("UPN, email, display name, or object ID")
        self._search.textChanged.connect(self._on_search_edited)
        self._search_live = QPushButton("Search live users…")
        self._search_live.clicked.connect(self._start_search)
        lookup_row.addWidget(self._search, stretch=1)
        lookup_row.addWidget(self._search_live)

        self._candidates = QListWidget()
        self._candidates.setMaximumHeight(_CANDIDATES_MAX_HEIGHT)
        self._candidates.hide()
        self._candidates.itemSelectionChanged.connect(self._on_candidate_selection_changed)

        self._use_selected = QPushButton("Use selected user")
        self._use_selected.setEnabled(False)
        self._use_selected.hide()
        self._use_selected.clicked.connect(self._confirm_selected_user)

        self._verify = QPushButton("Verify user and load TAP")
        self._verify.clicked.connect(self._start_verify)

        self._user_label = QLabel("User: not selected")
        self._user_label.setWordWrap(True)

        meta_frame = QFrame()
        meta_frame.setFrameShape(QFrame.Shape.StyledPanel)
        meta_form = QFormLayout(meta_frame)
        meta_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._status = QLabel("—")
        self._created = QLabel("—")
        self._starts = QLabel("—")
        self._expires = QLabel("—")
        self._one_time = QLabel("—")
        self._usable = QLabel("—")
        self._method_id = QLabel("—")
        self._method_id.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label, widget in (
            ("Status", self._status),
            ("Created", self._created),
            ("Valid from", self._starts),
            ("Expiration", self._expires),
            ("One-time use", self._one_time),
            ("Method usable", self._usable),
            ("Method ID", self._method_id),
        ):
            name = QLabel(label)
            name.setObjectName("SectionHeading")
            meta_form.addRow(name, widget)

        self._revoke = QPushButton("Revoke TAP…")
        self._revoke.setEnabled(False)
        self._revoke.clicked.connect(self._start_revoke)

        self._remove_teams = QPushButton("Remove associated Teams message…")
        self._remove_teams.setObjectName("SecondaryAction")
        self._remove_teams.hide()
        self._remove_teams.clicked.connect(self._start_early_teams_cleanup)

        self._message = QLabel()
        self._message.setWordWrap(True)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addWidget(self._policy)
        layout.addLayout(lookup_row)
        layout.addWidget(self._candidates)
        layout.addWidget(self._use_selected)
        layout.addWidget(self._user_label)
        layout.addWidget(self._verify)
        layout.addWidget(meta_frame)
        layout.addWidget(self._revoke)
        layout.addWidget(self._remove_teams)
        layout.addWidget(self._message)
        layout.addWidget(self._progress)
        layout.addStretch()
        self._refresh_policy_text()

    def bind_graph(
        self,
        graph: GraphStateController,
        *,
        cleanup_store: TapMessageCleanupStore | None = None,
    ) -> None:
        if self._controller is not None:
            self._controller.inspect_completed.disconnect(self._on_inspect_completed)
            self._controller.revoke_completed.disconnect(self._on_revoke_completed)
            self._controller.operation_failed.disconnect(self._on_operation_failed)
            self._controller.search_completed.disconnect(self._on_search_completed)
            self._controller.confirm_user_completed.disconnect(self._on_confirm_completed)
            self._controller.resolve_completed.disconnect(self._on_resolve_completed)
            self._controller.early_review_completed.disconnect(self._on_early_review_completed)
            self._controller.early_cleanup_completed.disconnect(
                self._on_early_cleanup_completed
            )
        self._graph = graph
        self._controller = TapRevokeController(
            graph.service,
            cleanup_store=cleanup_store,
        )
        self._controller.inspect_completed.connect(self._on_inspect_completed)
        self._controller.revoke_completed.connect(self._on_revoke_completed)
        self._controller.operation_failed.connect(self._on_operation_failed)
        self._controller.search_completed.connect(self._on_search_completed)
        self._controller.confirm_user_completed.connect(self._on_confirm_completed)
        self._controller.resolve_completed.connect(self._on_resolve_completed)
        self._controller.early_review_completed.connect(self._on_early_review_completed)
        self._controller.early_cleanup_completed.connect(self._on_early_cleanup_completed)

    def set_graph_policy(
        self,
        *,
        connected: bool,
        tap_readwrite: bool,
        tenant_id: str | None,
        graph_generation: int | None = None,
        operator_object_id: str | None = None,
    ) -> None:
        previous_connected = self._connected
        previous_tenant = self._tenant_id
        previous_generation = self._graph_generation
        previous_operator = self._operator_object_id
        self._connected = connected
        self._tap_readwrite = tap_readwrite
        self._tenant_id = tenant_id
        self._graph_generation = graph_generation
        self._operator_object_id = operator_object_id
        if (
            not connected
            or previous_connected != connected
            or previous_tenant != tenant_id
            or previous_generation != graph_generation
            or previous_operator != operator_object_id
        ):
            if self._controller is not None:
                self._controller.invalidate_pending()
            self._invalidate_user_selection(clear_message=False)
        self._refresh_policy_text()
        self._sync_buttons()

    def prefill_upn(self, upn: str) -> None:
        self._search.blockSignals(True)
        self._search.setText(upn.strip())
        self._search.blockSignals(False)
        self._invalidate_user_selection()

    def _on_search_edited(self) -> None:
        self._invalidate_user_selection()

    def _invalidate_user_selection(self, *, clear_message: bool = True) -> None:
        self._prepared_user = None
        self._pending_inspect_after_resolve = False
        self._clear_early_cleanup()
        self._clear_candidates()
        self._clear_tap_verification()
        self._user_label.setText("User: not selected")
        if clear_message:
            self._message.clear()
        self._sync_buttons()

    def _clear_tap_verification(self) -> None:
        self._user = None
        self._method = None
        self._verified_upn = None
        self._binding = None
        self._clear_metadata()
        self._revoke.setEnabled(False)

    def _clear_candidates(self) -> None:
        self._candidates.clear()
        self._candidates.hide()
        self._use_selected.hide()
        self._use_selected.setEnabled(False)

    def _verification_ready(self) -> bool:
        if self._user is None or self._method is None or self._binding is None:
            return False
        if self._verified_upn is None:
            return False
        if self._prepared_user is None:
            return False
        if self._user.id.casefold() != self._prepared_user.id.casefold():
            return False
        upn = self._user.user_principal_name
        if not upn or upn.strip().casefold() != self._verified_upn.casefold():
            return False
        current = self._search.text().strip()
        if not current or current.casefold() != self._verified_upn.casefold():
            return False
        return True

    def _refresh_policy_text(self) -> None:
        if not self._connected:
            self._policy.setText("Connect to Microsoft Graph to revoke a Temporary Access Pass.")
            return
        if not self._tap_readwrite:
            self._policy.setText(
                "This operator session is missing UserAuthMethod-TAP.ReadWrite.All. "
                "Grant the scope and sign in again."
            )
            return
        tenant = self._tenant_id or "—"
        self._policy.setText(
            f"Tenant: {tenant}. Requires Entra administrator privileges. "
            "Revoking a TAP does not delete Teams messages; scheduled cleanup still "
            "runs after TAP expiration unless removed separately."
        )

    def _sync_buttons(self) -> None:
        ready = self._connected and self._tap_readwrite
        busy = self._controller is not None and self._controller.busy
        has_query = bool(self._search.text().strip())
        self._search.setEnabled(ready and not busy)
        self._search_live.setEnabled(ready and not busy and has_query)
        self._verify.setEnabled(ready and not busy and (self._prepared_user is not None or has_query))
        self._use_selected.setEnabled(
            ready
            and not busy
            and self._candidates.currentItem() is not None
        )
        self._revoke.setEnabled(
            ready and not busy and self._verification_ready()
        )
        show_early = (
            self._remove_teams.isVisible()
            and ready
            and not busy
            and not self._early_review_pending
        )
        self._remove_teams.setEnabled(show_early)

    def _clear_early_cleanup(self) -> None:
        self._early_revoke_user_id = None
        self._early_revoke_method_id = None
        self._early_reviews = ()
        self._early_review = None
        self._early_review_session_generation = None
        self._early_review_pending = False
        self._remove_teams.hide()

    def _offer_early_teams_cleanup(self, *, user_object_id: str, method_id: str) -> None:
        if self._controller is None or not self._controller.has_cleanup_store:
            return
        self._early_revoke_user_id = user_object_id
        self._early_revoke_method_id = method_id
        self._early_review = None
        self._remove_teams.show()
        self._early_review_pending = True
        self._sync_buttons()
        self._set_busy(True, "Checking Teams message association…")
        try:
            self._controller.review_early_teams_cleanup(
                user_object_id=user_object_id,
                authentication_method_id=method_id,
            )
        except ValueError as error:
            self._early_review_pending = False
            self._message.setText(
                f"{self._message.text()} {error}".strip()
            )
            self._sync_buttons()

    def _start_early_teams_cleanup(self) -> None:
        if self._controller is None or self._early_revoke_user_id is None:
            return
        if self._early_review_session_generation is None:
            self._message.setText(
                "Teams message association review is stale. Revoke again or wait for review to finish."
            )
            return
        review = self._early_review
        if review is None and self._early_reviews:
            review = TapEarlyCleanupRecordPickerDialog.pick(
                reviews=self._early_reviews,
                parent=self,
            )
            if review is None:
                self._message.setText(
                    "Teams message removal cancelled. Scheduled expiration cleanup still applies."
                )
                return
            self._early_review = review
        if review is None:
            self._message.setText(
                "No associated Teams cleanup record was found for this TAP."
            )
            return
        if not TapEarlyCleanupConfirmDialog.confirm(
            parent=self,
            review=review,
        ):
            self._message.setText(
                "Teams message removal cancelled. Scheduled expiration cleanup still applies."
            )
            return
        binding = binding_from_record(review.record)
        self._set_busy(True, "Soft-deleting Teams TAP message…")
        try:
            self._controller.execute_early_teams_cleanup(
                binding=binding,
                session_generation=self._early_review_session_generation,
            )
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _on_early_review_completed(self, payload: object) -> None:
        assert isinstance(payload, TapEarlyCleanupReviewPayload)
        if payload.user_object_id != self._early_revoke_user_id:
            return
        if payload.authentication_method_id != self._early_revoke_method_id:
            return
        if self._graph_generation is not None and payload.session_generation != self._graph_generation:
            self._early_review_pending = False
            self._set_busy(False)
            self._message.setText(
                "The Microsoft Graph session changed during review. "
                "Try Remove associated Teams message again."
            )
            self._sync_buttons()
            return
        self._early_review_pending = False
        self._early_reviews = payload.reviews
        self._early_review_session_generation = payload.session_generation
        self._set_busy(False)
        if not payload.reviews:
            self._early_review = None
            self._remove_teams.hide()
        elif len(payload.reviews) == 1:
            self._early_review = payload.reviews[0]
            self._remove_teams.show()
        else:
            self._early_review = None
            self._remove_teams.show()
            self._message.setText(
                f"{len(payload.reviews)} Teams messages contain this TAP. "
                "Choose Remove associated Teams message… to pick the record to soft-delete."
            )
        self._sync_buttons()

    def _on_early_cleanup_completed(self, payload: object) -> None:
        assert isinstance(payload, TapEarlyCleanupExecutePayload)
        self._set_busy(False)
        result = payload.result
        review = result.review
        parts = [review.summary]
        if review.detail:
            parts.append(review.detail)
        self._message.setText(" ".join(parts))
        self._early_review = review
        self._sync_buttons()

    def _start_search(self) -> None:
        if self._controller is None:
            return
        self._clear_tap_verification()
        self._prepared_user = None
        self._user_label.setText("User: not selected")
        self._set_busy(True, "Searching live users…")
        try:
            self._controller.search_live_users(self._search.text())
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _confirm_selected_user(self) -> None:
        if self._controller is None:
            return
        item = self._candidates.currentItem()
        if item is None:
            return
        object_id = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(object_id, str) or not object_id:
            return
        self._clear_tap_verification()
        self._set_busy(True, "Confirming selected user…")
        try:
            self._controller.confirm_selected_user(
                object_id,
                input_token=self._search.text().strip(),
                search_generation=self._search_generation,
                search_tenant_id=self._search_tenant_id,
            )
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _start_verify(self) -> None:
        if self._controller is None:
            return
        self._clear_tap_verification()
        if self._prepared_user is not None:
            self._run_inspect(self._prepared_user)
            return
        self._pending_inspect_after_resolve = True
        self._set_busy(True, "Resolving user…")
        try:
            self._controller.resolve_user(self._search.text())
        except ValueError as error:
            self._pending_inspect_after_resolve = False
            self._set_busy(False)
            self._message.setText(str(error))

    def _run_inspect(self, live: LiveUser) -> None:
        if self._controller is None:
            return
        self._set_busy(True, "Loading Temporary Access Pass metadata…")
        try:
            self._controller.inspect_user(live)
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _apply_prepared_user(self, live: LiveUser) -> None:
        self._prepared_user = live
        upn = (live.user_principal_name or "").strip()
        self._search.blockSignals(True)
        self._search.setText(upn or self._search.text())
        self._search.blockSignals(False)
        self._user_label.setText(
            f"Selected: {live.display_name or '—'} · {live.user_principal_name or '—'}"
        )
        self._clear_tap_verification()
        self._sync_buttons()

    def _start_revoke(self) -> None:
        if self._controller is None or not self._verification_ready():
            if self._method is not None and not self._verification_ready():
                self._message.setText(
                    "User identity changed since verification. "
                    "Select the user and verify again before revoking."
                )
            return
        assert self._user is not None
        assert self._method is not None
        assert self._binding is not None
        if not TapRevokeConfirmDialog.confirm(
            parent=self,
            user=self._user,
            method=self._method,
        ):
            self._message.setText("Revoke cancelled.")
            return
        self._set_busy(True, "Revoking Temporary Access Pass…")
        try:
            self._controller.revoke(
                user=self._user,
                method=self._method,
                binding=self._binding,
            )
        except ValueError as error:
            self._set_busy(False)
            self._message.setText(str(error))

    def _on_search_completed(self, payload: object) -> None:
        assert isinstance(payload, TapRevokeSearchPayload)
        self._set_busy(False)
        if payload.search_text.strip().casefold() != self._search.text().strip().casefold():
            return
        self._search_generation = payload.graph_generation
        self._search_tenant_id = payload.tenant_id
        self._clear_candidates()
        candidates = payload.result.candidates
        if not candidates:
            self._message.setText(
                "No matching users were found. Refine the search or enter an exact UPN."
            )
            return
        for candidate in candidates:
            item = QListWidgetItem(format_assisted_user_candidate(candidate))
            item.setData(Qt.ItemDataRole.UserRole, candidate.object_id)
            self._candidates.addItem(item)
        self._candidates.show()
        self._use_selected.show()
        self._message.setText(
            f"{len(candidates)} possible match(es). Select a user, then choose "
            "Use selected user, or enter an exact identifier and verify directly."
        )
        self._sync_buttons()

    def _on_confirm_completed(self, payload: object) -> None:
        assert isinstance(payload, TapRevokeConfirmUserPayload)
        self._set_busy(False)
        if payload.live is None:
            self._message.setText(payload.message or "Could not confirm the selected user.")
            self._sync_buttons()
            return
        self._apply_prepared_user(payload.live)
        self._message.setText(
            "User confirmed from Microsoft Graph. Choose Verify user and load TAP when ready."
        )

    def _on_resolve_completed(self, payload: object) -> None:
        assert isinstance(payload, TapRevokeResolvePayload)
        if not self._pending_inspect_after_resolve and payload.live is not None:
            self._set_busy(False)
        if payload.live is None:
            self._pending_inspect_after_resolve = False
            self._set_busy(False)
            self._message.setText(payload.message or "User could not be resolved.")
            self._sync_buttons()
            return
        self._apply_prepared_user(payload.live)
        if self._pending_inspect_after_resolve:
            self._pending_inspect_after_resolve = False
            self._run_inspect(payload.live)
            return
        self._set_busy(False)
        self._message.setText(
            "User resolved. Choose Verify user and load TAP when ready."
        )

    def _on_candidate_selection_changed(self) -> None:
        self._sync_buttons()

    def _on_inspect_completed(self, payload: object) -> None:
        assert isinstance(payload, TapRevokeInspectPayload)
        self._set_busy(False)
        if payload.result is not None:
            self._clear_tap_verification()
            self._message.setText(payload.result.message)
            if payload.user.user_principal_name:
                self._user_label.setText(
                    f"Selected: {payload.user.display_name or '—'} · "
                    f"{payload.user.user_principal_name}"
                )
            self._sync_buttons()
            return
        self._user = payload.user
        self._method = payload.method
        self._binding = payload.binding
        self._verified_upn = (
            payload.binding.verified_upn if payload.binding is not None else None
        )
        if self._verified_upn:
            self._search.blockSignals(True)
            self._search.setText(self._verified_upn)
            self._search.blockSignals(False)
        self._prepared_user = payload.user
        self._user_label.setText(
            f"Verified: {payload.user.display_name or '—'} · "
            f"{payload.user.user_principal_name or '—'}"
        )
        if payload.method is None:
            self._message.setText("No Temporary Access Pass method exists for this user.")
        else:
            self._apply_metadata(payload.method)
            self._message.setText("Review metadata, then choose Revoke TAP when ready.")
        self._sync_buttons()

    def _on_revoke_completed(self, payload: object) -> None:
        from mono365.ui.tap_revoke_state import TapRevokeExecutePayload

        assert isinstance(payload, TapRevokeExecutePayload)
        self._set_busy(False)
        result = payload.result
        self._message.setText(result.message)
        if result.outcome is TapRevokeOutcome.REVOKED:
            user_id = self._user.id if self._user is not None else None
            method_id = result.method_id
            self._invalidate_user_selection(clear_message=False)
            self._message.setText(result.message)
            if user_id and method_id:
                self._offer_early_teams_cleanup(
                    user_object_id=user_id,
                    method_id=method_id,
                )
        elif result.outcome is TapRevokeOutcome.NOT_FOUND:
            self._clear_tap_verification()
        self._sync_buttons()

    def _on_operation_failed(self, message: str) -> None:
        self._pending_inspect_after_resolve = False
        self._set_busy(False)
        self._message.setText(message)
        self._sync_buttons()

    def _apply_metadata(self, method: TapAuthenticationMethod) -> None:
        self._status.setText(method.status_label())
        self._created.setText(format_datetime_for_display(method.created_at) or "—")
        self._starts.setText(format_datetime_for_display(method.starts_at) or "—")
        self._expires.setText(format_datetime_for_display(method.expires_at) or "—")
        if method.is_usable_once is True:
            self._one_time.setText("Yes")
        elif method.is_usable_once is False:
            self._one_time.setText("No")
        else:
            self._one_time.setText("—")
        if method.is_usable is True:
            self._usable.setText("Yes")
        elif method.is_usable is False:
            self._usable.setText("No")
        else:
            self._usable.setText("—")
        self._method_id.setText(method.method_id)

    def _clear_metadata(self) -> None:
        for widget in (
            self._status,
            self._created,
            self._starts,
            self._expires,
            self._one_time,
            self._usable,
            self._method_id,
        ):
            widget.setText("—")

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        if busy:
            self._progress.show()
            if message:
                self._message.setText(message)
        else:
            self._progress.hide()
        self._sync_buttons()
