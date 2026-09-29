"""Resolve UPNs lifecycle and correlation hardening tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.assisted_resolution import AssistedResolutionResult
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    apply_assisted_live_user,
    format_selected_upns,
    row_is_copyable,
)
from mono365.ui.upn_resolver_state import (
    UpnAssistedApplyPayload,
    UpnAssistedSearchPayload,
    UpnResolverController,
    _UpnWorker,
)
from mono365.ui.views.resolve_upns import ResolveUpnsView
from tests.test_action_resolution import _user


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _row(row_id: str, status: UpnResolutionStatus, upn: str | None = "u@x.com") -> UpnResolutionRow:
    return UpnResolutionRow(
        row_id=row_id,
        original_input=row_id,
        lookup_text=row_id,
        status=status,
        object_id="oid",
        display_name="N",
        user_principal_name=upn,
        mail=None,
        user_type="Member",
        account_enabled=True,
        message=None,
    )


def _batch(
    *rows: UpnResolutionRow,
    batch_id: str = "batch-a",
    tenant_id: str = "tenant-a",
) -> UpnResolutionBatch:
    return UpnResolutionBatch(
        batch_id=batch_id,
        tenant_id=tenant_id,
        graph_generation=1,
        rows=tuple(rows),
    )


def test_filter_preserves_hidden_selections(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(
        _row("a", UpnResolutionStatus.EXACT, "a@x.com"),
        _row("b", UpnResolutionStatus.EXACT, "b@x.com"),
        _row("c", UpnResolutionStatus.UNRESOLVED, None),
    )
    view._batch = batch
    view._batch_stale = False
    view._selected_row_ids = {"a", "b"}
    view._apply_filter("Needs review")
    view._apply_filter("All")
    assert view._selected_row_ids == {"a", "b"}


def test_hidden_selections_included_in_copy_format(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(
        _row("a", UpnResolutionStatus.EXACT, "a@x.com"),
        _row("b", UpnResolutionStatus.EXACT, "b@x.com"),
    )
    view._batch = batch
    view._selected_row_ids = {"a", "b"}
    view._apply_filter("Exact")
    text = format_selected_upns(batch.rows, frozenset(view._selected_row_ids))
    assert text.splitlines() == ["a@x.com", "b@x.com"]
    view._update_action_states()
    assert view._copy_upns.isEnabled()


def test_select_exact_survives_filter_roundtrip(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(
        _row("exact", UpnResolutionStatus.EXACT, "e@x.com"),
        _row("assist", UpnResolutionStatus.ASSISTED, "s@x.com"),
    )
    view._batch = batch
    view._batch_stale = False
    view._select_exact_only()
    view._apply_filter("Assisted")
    view._apply_filter("All")
    assert view._selected_row_ids == {"exact"}


def test_stale_assisted_apply_does_not_replace_batch(qapp) -> None:
    view = ResolveUpnsView()
    batch_b = _batch(_row("b", UpnResolutionStatus.EXACT), batch_id="batch-b")
    view._batch = batch_b
    batch_a = _batch(_row("a", UpnResolutionStatus.UNRESOLVED), batch_id="batch-a")
    live = _user(upn="new@x.com")
    updated_a = apply_assisted_live_user(batch_a, "a", live)
    payload = UpnAssistedApplyPayload(
        batch=updated_a,
        batch_id=batch_a.batch_id,
        tenant_id=batch_a.tenant_id,
        row_id="a",
        apply_token=1,
    )
    view._assisted_apply_done(payload)
    assert view._batch.batch_id == "batch-b"


def test_assisted_apply_wrong_row_id_ignored(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(_row("a", UpnResolutionStatus.UNRESOLVED), batch_id="batch-a")
    view._batch = batch
    live = _user(upn="new@x.com")
    updated = apply_assisted_live_user(batch, "a", live)
    payload = UpnAssistedApplyPayload(
        batch=updated,
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        row_id="missing",
        apply_token=1,
    )
    view._assisted_apply_done(payload)
    assert view._batch.rows[0].status is UpnResolutionStatus.UNRESOLVED


def test_assisted_apply_current_batch_succeeds(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(_row("a", UpnResolutionStatus.UNRESOLVED), batch_id="batch-a")
    view._batch = batch
    live = _user(upn="new@x.com")
    updated = apply_assisted_live_user(batch, "a", live)
    payload = UpnAssistedApplyPayload(
        batch=updated,
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        row_id="a",
        apply_token=1,
    )
    view._assisted_apply_done(payload)
    assert view._batch.rows[0].status is UpnResolutionStatus.ASSISTED
    assert "a" in view._selected_row_ids


def test_stale_search_payload_ignored_by_view(qapp) -> None:
    view = ResolveUpnsView()
    view._batch = _batch(_row("a", UpnResolutionStatus.UNRESOLVED), batch_id="current")
    payload = UpnAssistedSearchPayload(
        batch_id="old-batch",
        row_id="a",
        original_input="a",
        search_text="a",
        result=AssistedResolutionResult("a", "a", ()),
        graph_generation=1,
        tenant_id="tenant-a",
        search_token=1,
    )
    view._assisted_dialog = MagicMock()
    view._assisted_search_done(payload)
    view._assisted_dialog.set_candidates.assert_not_called()


def test_controller_ignores_assisted_search_on_tenant_mismatch(qapp) -> None:
    graph = MagicMock()
    graph.generation = 1
    graph.session = MagicMock(tenant_id="tenant-b")
    controller = UpnResolverController(graph)
    received: list[object] = []
    controller.assisted_search_completed.connect(received.append)
    payload = UpnAssistedSearchPayload(
        batch_id="b1",
        row_id="r",
        original_input="x",
        search_text="x",
        result=AssistedResolutionResult("x", "x", ()),
        graph_generation=1,
        tenant_id="tenant-a",
        search_token=1,
    )
    worker = _UpnWorker(lambda: None, kind="assisted_search", token=1, generation=1)
    controller._assisted_search_token = 1
    controller._assisted_search_done(worker, payload)
    assert received == []


def test_controller_ignores_stale_assisted_apply_tenant(qapp) -> None:
    graph = MagicMock()
    graph.generation = 1
    graph.session = MagicMock(tenant_id="tenant-b")
    controller = UpnResolverController(graph)
    received: list[object] = []
    controller.assisted_apply_completed.connect(received.append)
    batch = _batch(_row("a", UpnResolutionStatus.ASSISTED), batch_id="b1", tenant_id="tenant-a")
    payload = UpnAssistedApplyPayload(
        batch=batch,
        batch_id="b1",
        tenant_id="tenant-a",
        row_id="a",
        apply_token=1,
    )
    worker = _UpnWorker(lambda: None, kind="assisted_apply", token=1, generation=1)
    controller._assisted_apply_token = 1
    controller._assisted_apply_done(worker, payload)
    assert received == []


def test_copy_unresolved_blocked_when_stale(qapp) -> None:
    view = ResolveUpnsView()
    view._batch = _batch(
        UpnResolutionRow(
            row_id="u",
            original_input="bad",
            lookup_text="bad",
            status=UpnResolutionStatus.UNRESOLVED,
            object_id=None,
            display_name=None,
            user_principal_name=None,
            mail=None,
            user_type=None,
            account_enabled=None,
            message="nope",
        )
    )
    view._batch_stale = True
    view._copy_unresolved_clipboard()
    assert view._copy_status.text() == ""
