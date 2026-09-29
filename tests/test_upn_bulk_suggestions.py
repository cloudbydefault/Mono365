"""Bulk assisted suggestion discovery and apply for Resolve UPNs."""

from __future__ import annotations

import os
import threading
import time
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.assisted_resolution import (
    AssistedResolutionResult,
    AssistedUserCandidate,
    MatchStrength,
)
from mono365.graph.models import LiveUser
from mono365.tools.upn_bulk_suggestions import (
    BULK_SUGGESTION_SCORE_MARGIN,
    MAX_BULK_ASSISTED_WORKERS,
    UpnBulkSuggestion,
    UpnBulkSuggestionBatch,
    apply_bulk_suggestions,
    default_selected_suggestion_ids,
    discover_bulk_suggestions,
    filter_rows_with_suggestions,
    recommended_for_bulk_apply,
    suggestion_from_ranked,
    suggestion_from_search_error,
    suggestions_by_row_id,
)
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    format_selected_upns,
    row_is_copyable,
)
from mono365.ui.upn_resolver_state import (
    UpnBulkApplyCompletedPayload,
    UpnBulkApplyFailedPayload,
    UpnBulkSuggestionCompletedPayload,
    UpnBulkSuggestionFailedPayload,
    UpnResolverController,
    _UpnWorker,
)
from mono365.ui.views.resolve_upns import ResolveUpnsView
from tests.test_upn_resolver_hardening import _batch, _graph_mock, _row


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _candidate(
    object_id: str,
    *,
    score: float,
    strength: MatchStrength,
    upn: str = "u@x.com",
) -> AssistedUserCandidate:
    return AssistedUserCandidate(
        object_id=object_id,
        display_name="Name",
        user_principal_name=upn,
        mail=None,
        account_enabled=True,
        user_type="Member",
        score=score,
        strength=strength,
        reasons=("first-name prefix",),
    )


def _unresolved_row(row_id: str, original: str) -> UpnResolutionRow:
    return UpnResolutionRow(
        row_id=row_id,
        original_input=original,
        lookup_text=original,
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message="not found",
    )


def test_recommended_for_bulk_apply_clear_lead() -> None:
    top = _candidate("a", score=90, strength=MatchStrength.STRONG)
    assert recommended_for_bulk_apply(top, 75) is True
    assert recommended_for_bulk_apply(top, 90 - BULK_SUGGESTION_SCORE_MARGIN + 1) is False


def test_recommended_single_candidate() -> None:
    top = _candidate("a", score=50, strength=MatchStrength.STRONG)
    assert recommended_for_bulk_apply(top, None) is True


def test_possible_not_recommended() -> None:
    top = _candidate("a", score=90, strength=MatchStrength.POSSIBLE)
    assert recommended_for_bulk_apply(top, None) is False


def test_bulk_discovery_four_rows(qapp) -> None:
    batch = _batch(
        _unresolved_row("1", "a"),
        _unresolved_row("2", "b"),
        _unresolved_row("3", "c"),
        _unresolved_row("4", "d"),
    )

    def search(row_id: str, original: str) -> UpnBulkSuggestion:
        ranked = AssistedResolutionResult(
            original,
            original,
            (_candidate(row_id, score=80, strength=MatchStrength.STRONG),),
        )
        return suggestion_from_ranked(
            batch_id=batch.batch_id,
            row_id=row_id,
            original_input=original,
            ranked=ranked,
        )

    result = discover_bulk_suggestions(batch, search, max_workers=2)
    assert len(result.suggestions) == 4
    assert [s.row_id for s in result.suggestions] == ["1", "2", "3", "4"]


def test_strong_ambiguous_not_preselected() -> None:
    ranked = AssistedResolutionResult(
        "x",
        "x",
        (
            _candidate("a", score=90, strength=MatchStrength.STRONG),
            _candidate("b", score=85, strength=MatchStrength.STRONG),
        ),
    )
    suggestion = suggestion_from_ranked(
        batch_id="b",
        row_id="r",
        original_input="x",
        ranked=ranked,
    )
    assert suggestion.recommended_for_bulk_apply is False


def test_search_error_isolated(qapp) -> None:
    batch = _batch(_unresolved_row("1", "a"), _unresolved_row("2", "b"))

    def search(row_id: str, original: str) -> UpnBulkSuggestion:
        if row_id == "1":
            return suggestion_from_search_error(
                batch_id=batch.batch_id,
                row_id=row_id,
                original_input=original,
                message="Suggestion lookup failed.",
            )
        ranked = AssistedResolutionResult(
            original,
            original,
            (_candidate("x", score=80, strength=MatchStrength.STRONG),),
        )
        return suggestion_from_ranked(
            batch_id=batch.batch_id,
            row_id=row_id,
            original_input=original,
            ranked=ranked,
        )

    result = discover_bulk_suggestions(batch, search)
    assert result.suggestions[0].search_error is not None
    assert result.suggestions[1].top_object_id is not None


def test_duplicate_inputs_cached(qapp) -> None:
    batch = _batch(
        _unresolved_row("1", "adel va"),
        _unresolved_row("2", "adel va"),
    )
    calls: list[str] = []

    def search(row_id: str, original: str) -> UpnBulkSuggestion:
        calls.append(original)
        ranked = AssistedResolutionResult(
            original,
            original,
            (_candidate(row_id, score=80, strength=MatchStrength.STRONG),),
        )
        return suggestion_from_ranked(
            batch_id=batch.batch_id,
            row_id=row_id,
            original_input=original,
            ranked=ranked,
        )

    result = discover_bulk_suggestions(batch, search, max_workers=4)
    assert len(calls) == 1
    assert result.suggestions[0].row_id == "1"
    assert result.suggestions[1].row_id == "2"
    assert result.suggestions[0].top_object_id == result.suggestions[1].top_object_id


def test_concurrent_duplicate_inputs_one_search_per_normalized_key(qapp) -> None:
    batch = _batch(
        _unresolved_row("1", "adel va"),
        _unresolved_row("2", "alex wi"),
        _unresolved_row("3", "adel va"),
    )
    calls_lock = threading.Lock()
    calls: list[str] = []
    adel_in_search = threading.Event()
    release_adel = threading.Event()
    progress_hits: list[int] = []

    def search(row_id: str, original: str) -> UpnBulkSuggestion:
        with calls_lock:
            calls.append(original)
        if original == "adel va":
            adel_in_search.set()
            if not release_adel.wait(timeout=5):
                raise AssertionError("timed out waiting to release adel search")
        ranked = AssistedResolutionResult(
            original,
            original,
            (_candidate(row_id, score=80, strength=MatchStrength.STRONG),),
        )
        return suggestion_from_ranked(
            batch_id=batch.batch_id,
            row_id=row_id,
            original_input=original,
            ranked=ranked,
        )

    def progress(done: int, total: int) -> None:
        progress_hits.append(done)

    result_holder: list[UpnBulkSuggestionBatch] = []

    def run() -> None:
        result_holder.append(
            discover_bulk_suggestions(
                batch,
                search,
                max_workers=4,
                progress=progress,
            )
        )

    worker = threading.Thread(target=run)
    worker.start()
    assert adel_in_search.wait(timeout=5)
    with calls_lock:
        assert calls.count("adel va") == 1
    release_adel.set()
    worker.join(timeout=10)
    assert not worker.is_alive()
    with calls_lock:
        assert calls == ["adel va", "alex wi"] or calls == ["alex wi", "adel va"]
        assert len(calls) == 2
    result = result_holder[0]
    assert [s.row_id for s in result.suggestions] == ["1", "2", "3"]
    assert progress_hits[-1] == 3


def test_suggested_row_not_copyable(qapp) -> None:
    row = _unresolved_row("r", "x")
    assert not row_is_copyable(row)


def test_bulk_apply_refetches_by_object_id(qapp) -> None:
    batch = _batch(_unresolved_row("r", "x"))
    suggestion = UpnBulkSuggestion(
        batch_id=batch.batch_id,
        row_id="r",
        original_input="x",
        top_object_id="oid-1",
        display_name="N",
        user_principal_name="n@x.com",
        user_type="Member",
        account_enabled=True,
        match_strength=MatchStrength.STRONG,
        score=90,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=True,
        search_error=None,
    )
    suggestion_batch = UpnBulkSuggestionBatch(
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        graph_generation=batch.graph_generation,
        suggestions=(suggestion,),
    )
    fetched: list[str] = []

    def fetch_live(object_id: str) -> LiveUser:
        fetched.append(object_id)
        return LiveUser(
            id=object_id,
            display_name="Live",
            user_principal_name="live@x.com",
            mail=None,
            user_type="Member",
            account_enabled=True,
        )

    outcome = apply_bulk_suggestions(
        batch,
        suggestion_batch,
        frozenset({"r"}),
        fetch_live,
    )
    assert fetched == ["oid-1"]
    assert outcome.applied_row_ids == frozenset({"r"})
    assert outcome.batch.rows[0].status is UpnResolutionStatus.ASSISTED
    assert outcome.batch.rows[0].user_principal_name == "live@x.com"


def test_partial_bulk_apply(qapp) -> None:
    batch = _batch(_unresolved_row("ok", "a"), _unresolved_row("bad", "b"))
    suggestions = (
        UpnBulkSuggestion(
            batch_id=batch.batch_id,
            row_id="ok",
            original_input="a",
            top_object_id="oid-ok",
            display_name="N",
            user_principal_name="n@x.com",
            user_type="Member",
            account_enabled=True,
            match_strength=MatchStrength.STRONG,
            score=90,
            reasons=(),
            second_best_score=None,
            recommended_for_bulk_apply=True,
            search_error=None,
        ),
        UpnBulkSuggestion(
            batch_id=batch.batch_id,
            row_id="bad",
            original_input="b",
            top_object_id="oid-gone",
            display_name="N",
            user_principal_name="n@x.com",
            user_type="Member",
            account_enabled=True,
            match_strength=MatchStrength.STRONG,
            score=90,
            reasons=(),
            second_best_score=None,
            recommended_for_bulk_apply=True,
            search_error=None,
        ),
    )
    suggestion_batch = UpnBulkSuggestionBatch(
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        graph_generation=batch.graph_generation,
        suggestions=suggestions,
    )

    def fetch_live(object_id: str) -> LiveUser:
        if object_id == "oid-gone":
            raise ValueError("Selected user is no longer available.")
        return LiveUser(
            id=object_id,
            display_name="Live",
            user_principal_name="live@x.com",
            mail=None,
            user_type="Member",
            account_enabled=True,
        )

    outcome = apply_bulk_suggestions(
        batch,
        suggestion_batch,
        frozenset({"ok", "bad"}),
        fetch_live,
    )
    assert outcome.applied_row_ids == frozenset({"ok"})
    assert outcome.failed_messages["bad"] == "Selected user is no longer available."
    assert outcome.batch.rows[0].status is UpnResolutionStatus.ASSISTED
    assert outcome.batch.rows[1].status is UpnResolutionStatus.UNRESOLVED


def test_stale_bulk_search_completion_ignored(qapp) -> None:
    controller = UpnResolverController(_graph_mock())
    received: list[object] = []
    controller.bulk_suggestion_completed.connect(received.append)
    controller._bulk_search_token = 1
    payload = UpnBulkSuggestionCompletedPayload(
        batch_id="b",
        tenant_id="tenant-a",
        graph_generation=1,
        suggestion_batch=UpnBulkSuggestionBatch("b", "tenant-a", 1, ()),
        bulk_search_token=1,
    )
    worker = _UpnWorker(lambda: None, kind="bulk_suggestion", token=1, generation=1)
    controller.invalidate_pending()
    controller._bulk_suggestion_done(worker, payload)
    assert received == []


def test_stale_bulk_apply_completion_ignored(qapp) -> None:
    controller = UpnResolverController(_graph_mock())
    received: list[object] = []
    controller.bulk_apply_completed.connect(received.append)
    controller._bulk_apply_token = 2
    batch = _batch(_row("a", UpnResolutionStatus.EXACT))
    payload = UpnBulkApplyCompletedPayload(
        batch=batch,
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        graph_generation=1,
        bulk_apply_token=2,
        applied_row_ids=frozenset(),
        failed_messages={},
    )
    worker = _UpnWorker(lambda: None, kind="bulk_apply", token=2, generation=1)
    controller._bulk_apply_token = 3
    controller._bulk_apply_done(worker, payload)
    assert received == []


def test_filter_preserves_suggestion_selection(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(
        _unresolved_row("s", "x"),
        _unresolved_row("n", "y"),
    )
    view._batch = batch
    view._batch_stale = False
    view._selected_suggestion_row_ids = {"s"}
    suggestion = UpnBulkSuggestion(
        batch_id=batch.batch_id,
        row_id="s",
        original_input="x",
        top_object_id="oid",
        display_name="N",
        user_principal_name="n@x.com",
        user_type="Member",
        account_enabled=True,
        match_strength=MatchStrength.STRONG,
        score=90,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=True,
        search_error=None,
    )
    view._suggestion_batch = UpnBulkSuggestionBatch(
        batch.batch_id,
        batch.tenant_id,
        batch.graph_generation,
        (suggestion,),
    )
    view._apply_filter("Suggested")
    view._apply_filter("All")
    assert view._selected_suggestion_row_ids == {"s"}


def test_fifty_row_batch_bounded_concurrency_and_order(qapp) -> None:
    rows = tuple(_unresolved_row(f"r{i}", f"user {i}") for i in range(50))
    batch = UpnResolutionBatch(
        batch_id="big",
        tenant_id="t",
        graph_generation=1,
        rows=rows,
    )
    active = 0
    max_active = 0
    lock = threading.Lock()
    progress_hits: list[int] = []

    def search(row_id: str, original: str) -> UpnBulkSuggestion:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.002)
        with lock:
            active -= 1
        ranked = AssistedResolutionResult(
            original,
            original,
            (_candidate(row_id, score=80, strength=MatchStrength.STRONG),),
        )
        return suggestion_from_ranked(
            batch_id=batch.batch_id,
            row_id=row_id,
            original_input=original,
            ranked=ranked,
        )

    def progress(done: int, total: int) -> None:
        progress_hits.append(done)

    result = discover_bulk_suggestions(
        batch,
        search,
        max_workers=MAX_BULK_ASSISTED_WORKERS,
        progress=progress,
    )
    assert max_active <= MAX_BULK_ASSISTED_WORKERS
    assert [s.row_id for s in result.suggestions] == [f"r{i}" for i in range(50)]
    assert progress_hits[-1] == 50


def test_default_selected_suggestion_ids() -> None:
    batch = UpnBulkSuggestionBatch(
        "b",
        "t",
        1,
        (
            UpnBulkSuggestion(
                batch_id="b",
                row_id="yes",
                original_input="a",
                top_object_id="1",
                display_name="N",
                user_principal_name="n@x.com",
                user_type="Member",
                account_enabled=True,
                match_strength=MatchStrength.STRONG,
                score=90,
                reasons=(),
                second_best_score=None,
                recommended_for_bulk_apply=True,
                search_error=None,
            ),
            UpnBulkSuggestion(
                batch_id="b",
                row_id="no",
                original_input="b",
                top_object_id="2",
                display_name="N",
                user_principal_name="n@x.com",
                user_type="Member",
                account_enabled=True,
                match_strength=MatchStrength.STRONG,
                score=90,
                reasons=(),
                second_best_score=88,
                recommended_for_bulk_apply=False,
                search_error=None,
            ),
        ),
    )
    assert default_selected_suggestion_ids(batch) == frozenset({"yes"})


def test_suggested_filter_display_only(qapp) -> None:
    batch = _batch(
        _row("e", UpnResolutionStatus.EXACT),
        _unresolved_row("s", "x"),
    )
    suggestion = UpnBulkSuggestion(
        batch_id=batch.batch_id,
        row_id="s",
        original_input="x",
        top_object_id="oid",
        display_name="N",
        user_principal_name="n@x.com",
        user_type="Member",
        account_enabled=True,
        match_strength=MatchStrength.STRONG,
        score=90,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=True,
        search_error=None,
    )
    suggestions = suggestions_by_row_id(
        UpnBulkSuggestionBatch(batch.batch_id, batch.tenant_id, 1, (suggestion,))
    )
    filtered = filter_rows_with_suggestions(batch.rows, "Suggested", suggestions)
    assert len(filtered) == 1
    assert filtered[0].row_id == "s"


def test_copy_excludes_unapplied_suggestion_display(qapp) -> None:
    batch = _batch(_unresolved_row("r", "x"))
    view = ResolveUpnsView()
    view._batch = batch
    view._selected_row_ids = {"r"}
    text = format_selected_upns(batch.rows, frozenset({"r"}))
    assert text == ""


def test_bulk_suggestion_outer_error_resets_busy_keeps_exact(qapp) -> None:
    view = ResolveUpnsView()
    graph = _graph_mock()
    controller = UpnResolverController(graph)
    view.bind_services(controller)
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id="tenant-a",
    )
    batch = _batch(
        _row("exact", UpnResolutionStatus.EXACT, "e@x.com"),
        _unresolved_row("u", "bad"),
        batch_id="batch-x",
        tenant_id="tenant-a",
    )
    view._batch = batch
    view._batch_stale = False
    view._bulk_suggestion_busy = True
    view._bulk_suggestion_failed(
        UpnBulkSuggestionFailedPayload(
            batch_id="batch-x",
            tenant_id="tenant-a",
            graph_generation=1,
            bulk_search_token=1,
            message="Finding suggestions failed.",
        )
    )
    assert not view._bulk_suggestion_busy
    assert view._batch is batch
    assert view._batch.rows[0].status is UpnResolutionStatus.EXACT
    assert view._suggestion_batch is None
    view._update_action_states()
    assert view._resolve.isEnabled()
    assert view._refresh_suggestions.isEnabled()


def test_bulk_apply_outer_error_resets_busy_no_assisted(qapp) -> None:
    view = ResolveUpnsView()
    graph = _graph_mock()
    controller = UpnResolverController(graph)
    view.bind_services(controller)
    view.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id="tenant-a",
    )
    batch = _batch(_unresolved_row("u", "x"), batch_id="batch-y", tenant_id="tenant-a")
    suggestion = UpnBulkSuggestion(
        batch_id=batch.batch_id,
        row_id="u",
        original_input="x",
        top_object_id="oid",
        display_name="N",
        user_principal_name="n@x.com",
        user_type="Member",
        account_enabled=True,
        match_strength=MatchStrength.STRONG,
        score=90,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=True,
        search_error=None,
    )
    view._batch = batch
    view._batch_stale = False
    view._suggestion_batch = UpnBulkSuggestionBatch(
        batch.batch_id,
        batch.tenant_id,
        batch.graph_generation,
        (suggestion,),
    )
    view._selected_suggestion_row_ids = {"u"}
    view._bulk_apply_busy = True
    view._bulk_apply_failed(
        UpnBulkApplyFailedPayload(
            batch_id="batch-y",
            tenant_id="tenant-a",
            graph_generation=1,
            bulk_apply_token=2,
            message="Applying suggestions failed.",
        )
    )
    assert not view._bulk_apply_busy
    assert view._batch.rows[0].status is UpnResolutionStatus.UNRESOLVED
    assert view._selected_suggestion_row_ids == {"u"}
    view._update_action_states()
    assert view._apply_suggestions.isEnabled()


def test_controller_bulk_suggestion_error_emits_payload(qapp) -> None:
    controller = UpnResolverController(_graph_mock())
    received: list[object] = []
    controller.bulk_suggestion_failed.connect(received.append)
    controller._bulk_search_token = 4
    controller._bulk_search_batch[4] = "batch-z"
    controller._bulk_search_tenant[4] = "tenant-a"
    worker = _UpnWorker(lambda: None, kind="bulk_suggestion", token=4, generation=1)
    controller._bulk_suggestion_error(worker, "boom")
    assert len(received) == 1
    payload = received[0]
    assert isinstance(payload, UpnBulkSuggestionFailedPayload)
    assert payload.batch_id == "batch-z"
    assert payload.message == "boom"


def test_stale_bulk_suggestion_failure_ignored(qapp) -> None:
    controller = UpnResolverController(_graph_mock())
    received: list[object] = []
    controller.bulk_suggestion_failed.connect(received.append)
    controller._bulk_search_token = 2
    controller._bulk_search_batch[1] = "batch-a"
    controller._bulk_search_tenant[1] = "tenant-a"
    worker = _UpnWorker(lambda: None, kind="bulk_suggestion", token=1, generation=1)
    controller._bulk_suggestion_error(worker, "stale")
    assert received == []


def test_stale_bulk_apply_failure_ignored(qapp) -> None:
    controller = UpnResolverController(_graph_mock())
    received: list[object] = []
    controller.bulk_apply_failed.connect(received.append)
    controller._bulk_apply_token = 5
    controller._bulk_apply_batch[4] = "batch-a"
    controller._bulk_apply_tenant[4] = "tenant-a"
    worker = _UpnWorker(lambda: None, kind="bulk_apply", token=4, generation=1)
    controller._bulk_apply_error(worker, "stale")
    assert received == []


def test_stale_bulk_failure_wrong_batch_ignored_in_view(qapp) -> None:
    view = ResolveUpnsView()
    batch = _batch(_unresolved_row("u", "x"), batch_id="batch-current")
    view._batch = batch
    view._bulk_suggestion_busy = True
    view._bulk_suggestion_failed(
        UpnBulkSuggestionFailedPayload(
            batch_id="batch-other",
            tenant_id="tenant-a",
            graph_generation=1,
            bulk_search_token=1,
            message="nope",
        )
    )
    assert view._bulk_suggestion_busy
