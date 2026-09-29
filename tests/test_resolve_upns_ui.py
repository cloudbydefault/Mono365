"""Resolve UPNs UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QSizePolicy

from mono365.actions.assisted_resolution import MatchStrength
from mono365.actions.resolution import NOT_FOUND_MESSAGE
from mono365.tools.upn_bulk_suggestions import (
    UpnBulkSuggestion,
    UpnBulkSuggestionBatch,
    resolve_upn_table_notes,
)
from mono365.tools.upn_resolver import UpnResolutionBatch, UpnResolutionRow, UpnResolutionStatus
from mono365.ui.upn_resolver_state import (
    UpnBulkApplyCompletedPayload,
    UpnBulkSuggestionCompletedPayload,
    UpnResolverController,
    UpnResolveCompletedPayload,
)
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


def _graph_ready_view(qapp) -> ResolveUpnsView:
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
    return view


def _helper_buttons(view: ResolveUpnsView) -> dict[str, object]:
    return {
        "apply": view._apply_suggestions,
        "refresh": view._refresh_suggestions,
        "review": view._review,
        "select_exact": view._select_exact,
        "select_resolved": view._select_resolved,
        "clear_selection": view._clear_selection,
        "copy_upns": view._copy_upns,
        "copy_mapping": view._copy_mapping,
        "copy_unresolved": view._copy_unresolved,
    }


def test_initial_helper_buttons_disabled(qapp) -> None:
    view = _graph_ready_view(qapp)
    helpers = _helper_buttons(view)
    for button in helpers.values():
        assert not button.isEnabled()
    assert view._paste.isEnabled()
    assert view._clear.isEnabled()
    assert view._resolve.isEnabled()


def test_after_suggestions_action_buttons_without_copy(qapp) -> None:
    view = _graph_ready_view(qapp)
    batch = UpnResolutionBatch(
        batch_id="b1",
        tenant_id="tenant",
        graph_generation=1,
        rows=(
            UpnResolutionRow(
                row_id="u",
                original_input="adel va",
                lookup_text="adel va",
                status=UpnResolutionStatus.UNRESOLVED,
                object_id=None,
                display_name=None,
                user_principal_name=None,
                mail=None,
                user_type=None,
                account_enabled=None,
                message=NOT_FOUND_MESSAGE,
            ),
        ),
    )
    suggestion = UpnBulkSuggestion(
        batch_id="b1",
        row_id="u",
        original_input="adel va",
        top_object_id="oid",
        display_name="Adele Vance",
        user_principal_name="adele@x.com",
        user_type="Member",
        account_enabled=True,
        match_strength=MatchStrength.STRONG,
        score=90,
        reasons=("first-name prefix", "surname prefix"),
        second_best_score=None,
        recommended_for_bulk_apply=True,
        search_error=None,
    )
    view._batch = batch
    view._batch_stale = False
    view._bulk_suggestion_done(
        UpnBulkSuggestionCompletedPayload(
            batch_id="b1",
            tenant_id="tenant",
            graph_generation=1,
            suggestion_batch=UpnBulkSuggestionBatch("b1", "tenant", 1, (suggestion,)),
            bulk_search_token=1,
        )
    )
    assert view._apply_suggestions.isEnabled()
    assert view._refresh_suggestions.isEnabled()
    assert view._review.isEnabled()
    assert not view._copy_upns.isEnabled()
    assert not view._copy_mapping.isEnabled()
    assert view._copy_unresolved.isEnabled()


def test_after_bulk_apply_copy_enabled_for_resolved_selection(qapp) -> None:
    view = _graph_ready_view(qapp)
    batch = UpnResolutionBatch(
        batch_id="b1",
        tenant_id="tenant",
        graph_generation=1,
        rows=(
            UpnResolutionRow(
                row_id="u",
                original_input="adel va",
                lookup_text="adel va",
                status=UpnResolutionStatus.ASSISTED,
                object_id="oid",
                display_name="Adele Vance",
                user_principal_name="adele@x.com",
                mail=None,
                user_type="Member",
                account_enabled=True,
                message=None,
            ),
        ),
    )
    view._batch = batch
    view._batch_stale = False
    view._selected_row_ids = {"u"}
    view._bulk_apply_done(
        UpnBulkApplyCompletedPayload(
            batch=batch,
            batch_id="b1",
            tenant_id="tenant",
            graph_generation=1,
            bulk_apply_token=1,
            applied_row_ids=frozenset({"u"}),
            failed_messages={},
        )
    )
    assert view._copy_upns.isEnabled()
    assert view._copy_mapping.isEnabled()


def test_suggested_row_notes_prefer_suggestion_reasons(qapp) -> None:
    row = UpnResolutionRow(
        row_id="u",
        original_input="adel va",
        lookup_text="adel va",
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=NOT_FOUND_MESSAGE,
    )
    suggestion = UpnBulkSuggestion(
        batch_id="b",
        row_id="u",
        original_input="adel va",
        top_object_id="oid",
        display_name="Adele Vance",
        user_principal_name="adele@x.com",
        user_type="Member",
        account_enabled=True,
        match_strength=MatchStrength.STRONG,
        score=90,
        reasons=("first-name prefix", "UPN similarity"),
        second_best_score=None,
        recommended_for_bulk_apply=True,
        search_error=None,
    )
    notes = resolve_upn_table_notes(row, suggestion)
    assert NOT_FOUND_MESSAGE not in notes
    assert "first-name prefix" in notes


def test_unresolved_without_suggestion_keeps_row_message() -> None:
    row = UpnResolutionRow(
        row_id="u",
        original_input="x",
        lookup_text="x",
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=NOT_FOUND_MESSAGE,
    )
    assert resolve_upn_table_notes(row, None) == NOT_FOUND_MESSAGE


def test_suggestion_search_error_in_notes() -> None:
    row = UpnResolutionRow(
        row_id="u",
        original_input="x",
        lookup_text="x",
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=NOT_FOUND_MESSAGE,
    )
    suggestion = UpnBulkSuggestion(
        batch_id="b",
        row_id="u",
        original_input="x",
        top_object_id=None,
        display_name=None,
        user_principal_name=None,
        user_type=None,
        account_enabled=None,
        match_strength=None,
        score=None,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=False,
        search_error="Suggestion lookup failed.",
    )
    assert resolve_upn_table_notes(row, suggestion) == "Suggestion lookup failed."
