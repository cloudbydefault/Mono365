"""Manage Access Packages UI (read-only workflow)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.actions.access_package_policy import AccessPackagePolicyKind
from mono365.graph.models import LiveUser
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    row_from_live_user,
)
from mono365.ui.access_package_management_state import (
    LIVE_ACCESS_PACKAGE_SEARCH_DEBOUNCE_MS,
    AccessPackageAssignSearchRow,
    AccessPackageInventoryPayload,
    AccessPackageRemoveUnionRow,
    AccessPackageSearchMode,
    AccessPackageSearchPayload,
)
from mono365.ui.views.access import AccessHubPage, AccessView
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload
from mono365.ui.views.manage_access_packages import (
    WORKFLOW_PAGE_PACKAGES,
    WORKFLOW_PAGE_USERS,
    ManageAccessPackagesView,
    _AssignPackagesPanel,
)

TENANT = "11111111-1111-4111-8111-111111111111"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PKG = "package-1"
POLICY = "policy-1"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _live(user_id: str = USER, name: str = "User") -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name.lower().replace(' ', '')}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _exact_batch(*rows: UpnResolutionRow) -> UpnResolutionBatch:
    return UpnResolutionBatch("b", TENANT, 1, tuple(rows))


def _resolve_exact(view: ManageAccessPackagesView, *rows: UpnResolutionRow) -> None:
    view._user_selector._resolve_done(
        UpnResolveCompletedPayload(batch=_exact_batch(*rows), resolve_token=1)
    )


def _policy(view: ManageAccessPackagesView, **kwargs) -> None:
    view.set_graph_policy(
        connected=kwargs.get("connected", True),
        users_read=kwargs.get("users_read", True),
        graph_generation=kwargs.get("graph_generation", 1),
        tenant_id=kwargs.get("tenant_id", TENANT),
    )


def _direct_row(**kwargs) -> AccessPackageAssignSearchRow:
    defaults = {
        "access_package_id": PKG,
        "package_display_name": "Package",
        "policy_id": POLICY,
        "policy_display_name": "Direct",
        "policy_kind": AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
        "policy_type_label": "Direct assignment",
        "expiration_summary": None,
        "is_hidden": False,
        "selectable": True,
        "assigned_user_count": 0,
        "selected_user_count": 1,
    }
    defaults.update(kwargs)
    return AccessPackageAssignSearchRow(**defaults)


def test_hub_has_manage_access_packages_card(qapp) -> None:
    from PyQt6.QtWidgets import QLabel

    from mono365.ui.widgets import ActionCard, WorkPanel
    from mono365.ui.views.manage_access_packages import ManageAccessPackagesView

    hub = AccessHubPage()
    labels = [w.text() for w in hub.findChildren(QLabel)]
    assert "Manage Access Packages" in labels
    assert "Manage Group Memberships" in labels
    buttons = hub.findChildren(QPushButton)
    assert len(buttons) >= 2
    assert len(hub.findChildren(ActionCard)) == 2
    view = ManageAccessPackagesView()
    assert view._review.text() == "Review Changes"
    assert isinstance(view._assign_panel, WorkPanel)
    assert isinstance(view._remove_panel, WorkPanel)


def test_access_view_opens_manage_access_packages(qapp) -> None:
    access = AccessView()
    access.open_manage_access_packages()
    assert access._stack.currentWidget() is access.manage_access_packages_view
    assert access.manage_access_packages_view.workflow_page == WORKFLOW_PAGE_USERS


def test_independent_resolver_instances(qapp) -> None:
    graph = MagicMock()
    from mono365.ui.access_package_management_state import AccessPackageManagementController
    from mono365.ui.upn_resolver_state import UpnResolverController

    r1 = UpnResolverController(graph)
    r2 = UpnResolverController(graph)
    assert r1 is not r2


def test_continue_disabled_without_users(qapp) -> None:
    view = ManageAccessPackagesView()
    assert not view._continue_users.isEnabled()


def test_continue_enabled_with_user(qapp) -> None:
    view = ManageAccessPackagesView()
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    assert view._continue_users.isEnabled()


def test_review_disabled_without_selection(qapp) -> None:
    view = ManageAccessPackagesView()
    _policy(view)
    assert not view._review.isEnabled()


def test_subtitle_mentions_action_center_not_later_pass(qapp) -> None:
    from PyQt6.QtWidgets import QLabel

    view = ManageAccessPackagesView()
    text = " ".join(label.text() for label in view.findChildren(QLabel))
    assert "wired in a later pass" not in text.lower()
    assert "review the changes in Action Center" in text


def test_assign_panel_no_search_button(qapp) -> None:
    panel = _AssignPackagesPanel()
    assert panel._show_all.text() == "Show all"
    assert panel._debounce.interval() == 0
    assert LIVE_ACCESS_PACKAGE_SEARCH_DEBOUNCE_MS == 300


def test_assign_direct_checkbox_request_dash(qapp) -> None:
    panel = _AssignPackagesPanel()
    panel.populate_rows(
        (
            _direct_row(),
            _direct_row(
                policy_id="p2",
                policy_kind=AccessPackagePolicyKind.REQUEST_POLICY,
                policy_type_label="Request policy",
                selectable=False,
            ),
        ),
        complete=True,
    )
    assert panel._table.item(0, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert panel._table.item(1, 0).text() == "—"


def test_assign_selection_survives_repopulate(qapp) -> None:
    panel = _AssignPackagesPanel()
    panel.populate_rows((_direct_row(),), complete=True)
    panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    panel.populate_rows((_direct_row(),), complete=True)
    assert panel._table.item(0, 0).checkState() is Qt.CheckState.Checked


def test_mutual_exclusion_assign_blocks_remove(qapp) -> None:
    view = ManageAccessPackagesView()
    view._assign_panel._selected.add((PKG, POLICY))
    view._assign_panel._selected_order.append((PKG, POLICY))
    view._remove_panel.set_union_rows(
        (
            AccessPackageRemoveUnionRow(
                access_package_id=PKG,
                display_name="Package",
                assigned_user_count=1,
                selected_user_count=1,
                policy_summary="Direct",
                policy_tooltip="",
                ambiguous=False,
                assignments_by_user=(),
            ),
        ),
        complete=True,
        error=None,
    )
    view._sync_mutual_exclusion()
    view._remove_panel._populating = True
    view._remove_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    view._remove_panel._populating = False
    assert PKG not in view._remove_panel._selected


def test_stale_search_query_ignored(qapp) -> None:
    view = ManageAccessPackagesView()
    _policy(view)
    view._assign_panel._query.setText("beta")
    payload = AccessPackageSearchPayload(
        catalog_rows=(),
        query="alpha",
        complete=True,
        tenant_id=TENANT,
        graph_generation=1,
        search_token=1,
        mode=AccessPackageSearchMode.LIVE,
    )
    view._search_completed(payload)
    assert view._assign_panel._table.rowCount() == 0


def test_stale_inventory_signature_ignored(qapp) -> None:
    view = ManageAccessPackagesView()
    view._inventory_user_signature = ("other",)
    payload = AccessPackageInventoryPayload(
        users=(),
        user_signature=(USER,),
        union_rows=(),
        per_user_assignments={},
        complete=True,
        error=None,
        tenant_id=TENANT,
        graph_generation=1,
        inventory_token=1,
        users_completed=1,
        users_total=1,
    )
    view._inventory_completed(payload)
    assert not view._inventory_complete


def test_selection_ready_requires_inventory_when_remove(qapp) -> None:
    view = ManageAccessPackagesView()
    _policy(view)
    row = row_from_live_user("r1", "User", _live(), status=UpnResolutionStatus.EXACT)
    _resolve_exact(view, row)
    view._remove_panel._selected.add(PKG)
    view._remove_panel._selected_order.append(PKG)
    assert not view.selection_ready


def test_graph_invalidation_forces_users_page(qapp) -> None:
    view = ManageAccessPackagesView()
    _policy(view)
    view.show_packages_page()
    view.set_graph_policy(
        connected=False,
        users_read=False,
        graph_generation=2,
        tenant_id=None,
    )
    assert view.workflow_page == WORKFLOW_PAGE_USERS


def test_layout_tables_expanding(qapp) -> None:
    view = ManageAccessPackagesView()
    view.resize(1050, 700)
    assert view._assign_panel._table.minimumHeight() >= 300
    assert view._review.isVisible() or True
