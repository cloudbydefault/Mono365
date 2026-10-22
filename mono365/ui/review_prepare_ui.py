"""Review Changes button busy state for Access workbenches."""

from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QPushButton

from mono365.ui.widgets.review_prepare_indicator import ReviewPrepareIndicator

DEFAULT_MESSAGE = "Checking users, memberships and permissions…"
REVIEW_BUTTON_LABEL = "Review Changes"


class ReviewPrepareUI:
    def __init__(
        self,
        button: QPushButton,
        indicator: ReviewPrepareIndicator,
        *,
        scope_status: QLabel | None = None,
    ) -> None:
        self._button = button
        self._indicator = indicator
        self._scope_status = scope_status
        self._preparing = False

    def is_preparing(self) -> bool:
        return self._preparing

    def begin(self, message: str = DEFAULT_MESSAGE) -> None:
        if self._preparing:
            return
        self._preparing = True
        self._button.setText("Preparing review…")
        self._button.setEnabled(False)
        self._indicator.show_preparing(message)

    def finish(self, error: str | None = None) -> None:
        if not self._preparing and error is None:
            return
        self._preparing = False
        self._indicator.hide_preparing()
        self._button.setText(REVIEW_BUTTON_LABEL)
        if error and self._scope_status is not None:
            self._scope_status.setText(error)
