"""Main-window workflow navigation after terminal operations."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QStackedWidget

from mono365.actions.definitions import (
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
)
from mono365.actions.plan import ActionStatus
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.main_window import MainWindow


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_navigate_to_workflow_origin_opens_manage_group_memberships(
    qapp, tmp_path: Path
) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window.navigate_to("action_center")
    try:
        window._navigate_to_workflow_origin(ACTION_MANAGE_GROUP_MEMBERSHIPS)
        access_stack = window._access_view.findChild(QStackedWidget)
        assert access_stack is not None
        assert (
            access_stack.currentWidget()
            is window._access_view.manage_group_memberships_view
        )
    finally:
        window.close()
        qapp.processEvents()


def test_new_action_clears_plan_and_navigates_when_allowed(
    qapp, tmp_path: Path
) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = MagicMock()
    plan.action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    plan.status = ActionStatus.SUCCEEDED
    window._action_flow._plan = plan
    window._action_flow._busy = False
    try:
        window.navigate_to("action_center")
        window._on_action_center_new_action()
        assert window._action_flow.plan is None
        access_stack = window._access_view.findChild(QStackedWidget)
        assert (
            access_stack.currentWidget()
            is window._access_view.manage_group_memberships_view
        )
    finally:
        window.close()
        qapp.processEvents()


def test_new_action_blocked_while_busy(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = MagicMock()
    plan.action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    plan.status = ActionStatus.SUCCEEDED
    window._action_flow._plan = plan
    window._action_flow._busy = True
    try:
        with patch(
            "mono365.ui.main_window.inform_action_blocked",
            return_value=None,
        ):
            window._on_action_center_new_action()
        assert window._action_flow.plan is plan
    finally:
        window.close()
        qapp.processEvents()


def test_hub_entry_blocked_when_other_workflow_preview_staged(
    qapp, tmp_path: Path
) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = MagicMock()
    plan.action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    plan.status = ActionStatus.PREVIEW_READY
    window._action_flow._plan = plan
    window._action_flow._busy = False
    map_view = window._access_view.manage_access_packages_view
    map_view.begin_new_operation = MagicMock()
    try:
        with patch(
            "mono365.ui.main_window.inform_action_blocked",
            return_value=None,
        ) as blocked:
            allowed = window._begin_fresh_workflow_entry(
                map_view,
                staged_action_id=ACTION_MANAGE_ACCESS_PACKAGES,
            )
        assert not allowed
        map_view.begin_new_operation.assert_not_called()
        assert window._action_flow.plan is plan
        blocked.assert_called_once()
    finally:
        window.close()
        qapp.processEvents()


def test_hub_entry_same_workflow_preview_discards_staged_plan(
    qapp, tmp_path: Path
) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = MagicMock()
    plan.action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    plan.status = ActionStatus.PREVIEW_READY
    window._action_flow._plan = plan
    window._action_flow._busy = False
    mgm_view = window._access_view.manage_group_memberships_view
    mgm_view.begin_new_operation = MagicMock()
    try:
        allowed = window._begin_fresh_workflow_entry(
            mgm_view,
            staged_action_id=ACTION_MANAGE_GROUP_MEMBERSHIPS,
        )
        assert allowed
        mgm_view.begin_new_operation.assert_called_once()
        assert window._action_flow.plan is None
    finally:
        window.close()
        qapp.processEvents()


def test_hub_entry_with_terminal_plan_keeps_action_center(
    qapp, tmp_path: Path
) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = MagicMock()
    plan.action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    plan.status = ActionStatus.SUCCEEDED
    window._action_flow._plan = plan
    window._action_flow._busy = False
    map_view = window._access_view.manage_access_packages_view
    map_view.begin_new_operation = MagicMock()
    try:
        allowed = window._begin_fresh_workflow_entry(
            map_view,
            staged_action_id=ACTION_MANAGE_ACCESS_PACKAGES,
        )
        assert allowed
        map_view.begin_new_operation.assert_called_once()
        assert window._action_flow.plan is plan
    finally:
        window.close()
        qapp.processEvents()


def test_fresh_entry_blocked_while_executing(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = MagicMock()
    plan.action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    plan.status = ActionStatus.EXECUTING
    window._action_flow._plan = plan
    window._action_flow._busy = False
    mgm_view = window._access_view.manage_group_memberships_view
    mgm_view.begin_new_operation = MagicMock()
    try:
        with patch(
            "mono365.ui.main_window.inform_action_blocked",
            return_value=None,
        ):
            allowed = window._begin_fresh_workflow_entry(
                mgm_view,
                staged_action_id=ACTION_MANAGE_GROUP_MEMBERSHIPS,
            )
        assert not allowed
        mgm_view.begin_new_operation.assert_not_called()
    finally:
        window.close()
        qapp.processEvents()
