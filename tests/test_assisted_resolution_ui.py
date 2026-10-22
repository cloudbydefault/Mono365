"""Assisted resolution UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.ui.assisted_user_resolution import AssistedUserResolutionDialog
from mono365.ui.views.action_center import ActionCenterView


def test_resolve_button_disabled_without_unresolved(qapp) -> None:
    view = ActionCenterView()
    view.set_assisted_resolution_available(False)
    assert not view._resolve_unresolved.isEnabled()


def test_resolve_button_enabled_with_unresolved(qapp) -> None:
    view = ActionCenterView()
    view.set_assisted_resolution_available(True)
    assert view._resolve_unresolved.isEnabled()


def test_use_selected_requires_explicit_selection(qapp) -> None:
    dialog = AssistedUserResolutionDialog(("adel van",), parent=None)
    assert not dialog._use_selected.isEnabled()


def test_failed_assisted_apply_clears_pending_and_skips_false_resolve(qapp, monkeypatch) -> None:
    from unittest.mock import MagicMock

    from mono365.ui.main_window import MainWindow

    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda *_args, **_kwargs: None,
    )
    dialog = MagicMock()
    window = MainWindow.__new__(MainWindow)
    window._assisted_dialog = dialog
    window._pending_assisted_token = "adel van"
    window._assisted_apply_pending = True
    window._pending_review_action_id = None
    window._action_center_view = MagicMock()
    window._action_flow = MagicMock()
    window._action_flow.plan = None
    window._refresh_action_center = MagicMock()

    window._action_preparation_failed("The selected user is no longer available.")
    assert window._pending_assisted_token is None
    assert window._assisted_apply_pending is False
    dialog.mark_token_resolved.assert_not_called()

    window._pending_assisted_token = None
    window._assisted_apply_pending = False
    window._action_plan_changed(MagicMock())
    dialog.mark_token_resolved.assert_not_called()
