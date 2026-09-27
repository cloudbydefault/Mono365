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
