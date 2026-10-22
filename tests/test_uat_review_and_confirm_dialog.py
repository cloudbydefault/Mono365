"""UAT fix: Review Changes busy state and scrollable confirm dialog."""

from __future__ import annotations

import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QScreen
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QPushButton, QScrollArea

from mono365.actions.definitions import (
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    capabilities_for_action,
)
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession
from mono365.actions.models import RiskLevel
from mono365.actions.plan import ActionPlan, ActionPreflight, ActionStatus
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.graph.models import OperatorIdentity
from mono365.tools.upn_resolver import UpnResolutionStatus, row_from_live_user
from mono365.ui.action_workflow import ActionConfirmDialog, apply_confirm_dialog_geometry
from mono365.ui.main_window import MainWindow
from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView

TENANT = "11111111-1111-4111-8111-111111111111"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 10, 22, 12, 0)


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _main_window(tmp_path) -> MainWindow:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    return MainWindow(paths, SettingsStore(paths.settings_file))


def _live():
    from mono365.graph.models import LiveUser

    return LiveUser(
        id=USER,
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _policy(view: ManageGroupMembershipsView) -> None:
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )


def _memberships_plan() -> ActionPlan:
    return ActionPlan(
        operation_id="op-mgm",
        action_id=ACTION_MANAGE_GROUP_MEMBERSHIPS,
        action_label="Manage group memberships",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_MANAGE_GROUP_MEMBERSHIPS),
    )


def _group_confirmation(line_count: int) -> str:
    return "\n".join(f"Add Sales Team {index:03d}" for index in range(line_count))


def _yes_button(dialog: ActionConfirmDialog) -> QPushButton:
    box = dialog.findChild(QDialogButtonBox)
    assert box is not None
    button = box.button(QDialogButtonBox.StandardButton.Yes)
    assert button is not None
    return button


def test_review_changes_shows_busy_state_immediately(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    view._user_selector._resolve_done(
        __import__(
            "mono365.ui.upn_resolver_state",
            fromlist=["UpnResolveCompletedPayload"],
        ).UpnResolveCompletedPayload(
            batch=__import__(
                "mono365.tools.upn_resolver",
                fromlist=["UpnResolutionBatch"],
            ).UpnResolutionBatch("b", TENANT, 1, (row,)),
            resolve_token=1,
        )
    )
    view.show_memberships_page()
    view._add_panel._selected.add("g1")
    view._add_panel._selected_order.append("g1")
    view._request_review()
    assert view._review.text() == "Preparing review…"
    assert view._review.isEnabled() is False
    assert view.is_review_preparing()
    assert not view._review_prepare_indicator.isHidden()
    view.finish_review_prepare()
    view.close()


def test_review_changes_ignores_duplicate_clicks_while_busy(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    received: list[int] = []
    view.review_prepare_requested.connect(lambda *_args: received.append(1))
    view._review_prepare.begin()
    view._request_review()
    assert received == []
    view.finish_review_prepare()
    view.close()


def test_preparation_success_clears_busy_and_navigates_to_action_center(
    tmp_path, qapp, monkeypatch
) -> None:
    window = _main_window(tmp_path)
    mgm = window._access_view.manage_group_memberships_view
    mgm._review_prepare.begin()
    window._pending_review_action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    navigated: list[str] = []
    monkeypatch.setattr(
        window,
        "navigate_to",
        lambda route: navigated.append(route),
    )
    window._action_flow._plan = _memberships_plan()
    window._action_preflight_changed(
        ActionPreflight(True, None, frozenset())
    )
    assert navigated == ["action_center"]
    assert mgm.is_review_preparing() is False
    window.close()


def test_preparation_failure_restores_memberships_review_button(
    tmp_path, qapp
) -> None:
    window = _main_window(tmp_path)
    mgm = window._access_view.manage_group_memberships_view
    mgm._review_prepare.begin()
    window._pending_review_action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    window._action_preparation_failed("Membership preview failed.")
    assert mgm._review.text() == "Review Changes"
    assert mgm.is_review_preparing() is False
    assert "Membership preview failed." in mgm._scope_status.text()
    assert window.__dict__.get("_pending_review_action_id") is None
    window.close()


def _deployment_session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.USERS_READ}),
        NOW,
        OperatorIdentity(
            object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def test_missing_deployment_auth_restores_memberships_review(
    tmp_path, qapp, monkeypatch
) -> None:
    window = _main_window(tmp_path)
    mgm = window._access_view.manage_group_memberships_view
    mgm._review_prepare.begin()
    blocked: list[str] = []
    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda _window, message: blocked.append(message),
    )
    window._graph_controller.service._test_session = None
    window._handle_manage_group_memberships_prepare((), (), ())
    assert not mgm.is_review_preparing()
    assert mgm._review.text() == "Review Changes"
    assert "Deployment authentication" in mgm._scope_status.text()
    assert window.__dict__.get("_pending_review_action_id") is None
    assert blocked
    window.close()


def test_invalid_deployment_session_restores_access_packages_review(
    tmp_path, qapp, monkeypatch
) -> None:
    window = _main_window(tmp_path)
    packages = window._access_view.manage_access_packages_view
    packages._review_prepare.begin()
    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda *_args, **_kwargs: None,
    )
    window._graph_controller.service._test_session = GraphSession(
        TENANT,
        "Test",
        "test@contoso.com",
        "home",
        frozenset({GraphCapability.USERS_READ}),
        NOW,
        OperatorIdentity(
            object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.POWERSHELL_TEST,
    )
    window._handle_manage_access_packages_prepare((), (), ())
    assert not packages.is_review_preparing()
    assert "Deployment authentication" in packages._scope_status.text()
    assert window.__dict__.get("_pending_review_action_id") is None
    window.close()


def test_synchronous_prepare_rejection_clears_pending(
    tmp_path, qapp, monkeypatch
) -> None:
    window = _main_window(tmp_path)
    mgm = window._access_view.manage_group_memberships_view
    mgm._review_prepare.begin()
    window._graph_controller.service._test_session = _deployment_session()
    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        window._action_flow,
        "prepare_manage_group_memberships",
        MagicMock(side_effect=ValueError("Group scope is invalid.")),
    )
    window._handle_manage_group_memberships_prepare((), ("g1",), ())
    assert window.__dict__.get("_pending_review_action_id") is None
    assert not mgm.is_review_preparing()
    assert "Group scope is invalid." in mgm._scope_status.text()
    window.close()


def test_preflight_not_ready_restores_review_without_navigation(
    tmp_path, qapp, monkeypatch
) -> None:
    window = _main_window(tmp_path)
    mgm = window._access_view.manage_group_memberships_view
    mgm._review_prepare.begin()
    window._pending_review_action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
    navigated: list[str] = []
    monkeypatch.setattr(
        window,
        "navigate_to",
        lambda route: navigated.append(route),
    )
    window._action_flow._plan = _memberships_plan()
    window._action_preflight_changed(
        ActionPreflight(
            False,
            "One or more groups cannot be changed with the current permissions.",
            frozenset({GraphCapability.GROUPS_READ}),
        )
    )
    assert navigated == []
    assert not mgm.is_review_preparing()
    assert "cannot be changed" in mgm._scope_status.text()
    assert window.__dict__.get("_pending_review_action_id") is None
    window.close()


def test_retry_after_preparation_failure_allows_new_review(qapp) -> None:
    view = ManageGroupMembershipsView()
    view.bind_services(MagicMock(), MagicMock(), user_resolver=MagicMock())
    _policy(view)
    view._review_prepare.begin()
    view.finish_review_prepare("Membership preview failed.")
    assert not view.is_review_preparing()
    received: list[int] = []
    view.review_prepare_requested.connect(lambda *_args: received.append(1))
    view._add_panel._selected.add("g1")
    view._add_panel._selected_order.append("g1")
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    view._user_selector._resolve_done(
        __import__(
            "mono365.ui.upn_resolver_state",
            fromlist=["UpnResolveCompletedPayload"],
        ).UpnResolveCompletedPayload(
            batch=__import__(
                "mono365.tools.upn_resolver",
                fromlist=["UpnResolutionBatch"],
            ).UpnResolutionBatch("b", TENANT, 1, (row,)),
            resolve_token=1,
        )
    )
    view.show_memberships_page()
    view._request_review()
    assert received == [1]
    assert view.is_review_preparing()
    view.finish_review_prepare()
    view.close()


def test_confirm_dialog_uses_scroll_area_for_long_summary(qapp) -> None:
    dialog = ActionConfirmDialog(
        _memberships_plan(),
        group_management_confirmation=_group_confirmation(27),
    )
    dialog.show()
    qapp.processEvents()
    scroll = dialog.findChild(QScrollArea, "ConfirmActionDetailsScroll")
    assert scroll is not None
    assert scroll.widget() is not None
    assert scroll.verticalScrollBar().maximum() > 0
    execute = _yes_button(dialog)
    cancel = dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Cancel
    )
    assert execute.isVisible()
    assert cancel.isVisible()
    dialog.close()


def test_confirm_dialog_many_lines_remain_scrollable(qapp) -> None:
    dialog = ActionConfirmDialog(
        _memberships_plan(),
        group_management_confirmation=_group_confirmation(120),
    )
    scroll = dialog.findChild(QScrollArea, "ConfirmActionDetailsScroll")
    assert scroll is not None
    assert scroll.widget().sizeHint().height() > 800
    dialog.close()


def test_confirm_dialog_typed_groups_token_required(qapp) -> None:
    dialog = ActionConfirmDialog(
        _memberships_plan(),
        group_management_confirmation=_group_confirmation(3),
    )
    execute = _yes_button(dialog)
    assert execute.isEnabled() is False
    assert dialog._typed is not None
    dialog._typed.setText("GROUPS")
    assert execute.isEnabled() is True
    dialog.close()


def test_confirm_dialog_respects_compact_screen_geometry(qapp, monkeypatch) -> None:
    class _Screen:
        def availableGeometry(self) -> QRect:
            return QRect(0, 0, 1050, 700)

    monkeypatch.setattr(
        QApplication,
        "primaryScreen",
        staticmethod(lambda: _Screen()),
    )
    dialog = ActionConfirmDialog(
        _memberships_plan(),
        group_management_confirmation=_group_confirmation(27),
    )
    apply_confirm_dialog_geometry(dialog)
    assert dialog.width() <= 1050
    assert dialog.height() <= 700
    dialog.close()


def test_confirm_dialog_default_geometry_within_large_screen(qapp, monkeypatch) -> None:
    class _Screen:
        def availableGeometry(self) -> QRect:
            return QRect(0, 0, 1440, 900)

    monkeypatch.setattr(
        QApplication,
        "primaryScreen",
        staticmethod(lambda: _Screen()),
    )
    dialog = ActionConfirmDialog(
        _memberships_plan(),
        group_management_confirmation=_group_confirmation(1),
    )
    apply_confirm_dialog_geometry(dialog)
    assert dialog.width() <= 760
    assert dialog.height() <= 520
    dialog.close()
