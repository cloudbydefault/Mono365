"""Resolve UPNs UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QSizePolicy

from mono365.tools.upn_resolver import UpnResolutionBatch, UpnResolutionRow, UpnResolutionStatus
from mono365.ui.upn_resolver_state import UpnResolverController, UpnResolveCompletedPayload
from mono365.ui.views.resolve_upns import RESOLVE_UPNS_TABLE_MIN_HEIGHT_PX, ResolveUpnsView
from mono365.ui.views.tools import ToolsHubPage, ToolsView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_tools_hub_exposes_resolve_upns(qapp) -> None:
    hub = ToolsHubPage()
    labels = [label.text() for label in hub.findChildren(QLabel)]
    assert "Resolve UPNs" in labels
    tools = ToolsView()
    assert tools.resolve_upns_view is not None


def test_resolve_page_table_dominates(qapp) -> None:
    view = ResolveUpnsView()
    assert view._table.minimumHeight() == RESOLVE_UPNS_TABLE_MIN_HEIGHT_PX
    assert view._table.sizePolicy().verticalPolicy() is QSizePolicy.Policy.Expanding


def test_resolve_disabled_without_graph(qapp) -> None:
    view = ResolveUpnsView()
    view.bind_services(UpnResolverController(MagicMock(session=None)))
    view.set_graph_policy(
        connected=False,
        users_read=False,
        graph_generation=0,
        tenant_id=None,
    )
    assert not view._resolve.isEnabled()


def test_resolve_enabled_with_users_read(qapp) -> None:
    view = ResolveUpnsView()
    graph = MagicMock()
    graph.session = object()
    view.bind_services(UpnResolverController(graph))
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id="tenant",
    )
    assert view._resolve.isEnabled()


def test_exact_row_selected_by_default(qapp) -> None:
    view = ResolveUpnsView()
    batch = UpnResolutionBatch(
        batch_id="b1",
        tenant_id="t",
        graph_generation=1,
        rows=(
            UpnResolutionRow(
                row_id="r1",
                original_input="Lee",
                lookup_text="Lee",
                status=UpnResolutionStatus.EXACT,
                object_id="id",
                display_name="Lee",
                user_principal_name="lee@x.com",
                mail=None,
                user_type="Member",
                account_enabled=True,
                message=None,
            ),
        ),
    )
    view._batch = batch
    view._batch_stale = False
    view._selected_row_ids = set()
    view._resolve_done(UpnResolveCompletedPayload(batch=batch, resolve_token=1))
    assert "r1" in view._selected_row_ids


def test_unresolved_row_not_selectable(qapp) -> None:
    view = ResolveUpnsView()
    batch = UpnResolutionBatch(
        batch_id="b1",
        tenant_id="t",
        graph_generation=1,
        rows=(
            UpnResolutionRow(
                row_id="r1",
                original_input="bad",
                lookup_text="bad",
                status=UpnResolutionStatus.UNRESOLVED,
                object_id=None,
                display_name=None,
                user_principal_name=None,
                mail=None,
                user_type=None,
                account_enabled=None,
                message="not found",
            ),
        ),
    )
    view._batch = batch
    view._batch_stale = False
    view._populate_table(batch.rows)
    item = view._table.item(0, 0)
    assert item.text() == "—"


def test_stale_session_disables_copy(qapp) -> None:
    view = ResolveUpnsView()
    view.bind_services(UpnResolverController(MagicMock(session=object())))
    batch = UpnResolutionBatch(
        batch_id="b1",
        tenant_id="t",
        graph_generation=1,
        rows=(
            UpnResolutionRow(
                row_id="r1",
                original_input="Lee",
                lookup_text="Lee",
                status=UpnResolutionStatus.EXACT,
                object_id="id",
                display_name="Lee",
                user_principal_name="lee@x.com",
                mail=None,
                user_type="Member",
                account_enabled=True,
                message=None,
            ),
        ),
    )
    view._batch = batch
    view._selected_row_ids = {"r1"}
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=2,
        tenant_id="t",
    )
    assert view._batch_stale
    assert not view._copy_upns.isEnabled()


def test_back_from_resolve_upns(qapp) -> None:
    tools = ToolsView()
    tools.open_resolve_upns()
    assert tools._stack.currentWidget() is tools.resolve_upns_view
    tools.resolve_upns_view.back_requested.emit()
    assert tools._stack.currentWidget() is tools._hub
