"""Unified audit text search (UI + disk tail)."""

from __future__ import annotations

import json
import os
from threading import Event
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import ActionAuditStore, AuditRecord, AuditTailSearchResult
from mono365.actions.audit_search import audit_record_text_match, normalize_audit_search_needle
from mono365.actions.definitions import ACTION_RESET_PASSWORD

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 31, 12, 0)


def _record(
    *,
    op: str = "op-1",
    requested_change: str | None = "Reset password",
    safe_error: str | None = None,
    verification: str = "verified_success",
    request_id: str | None = "req-1",
) -> AuditRecord:
    return AuditRecord(
        operation_id=op,
        action_id=ACTION_RESET_PASSWORD,
        action_label="Reset password",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        operator_upn="admin@example.test",
        started_at=NOW.isoformat(),
        completed_at=NOW.isoformat(),
        target_object_id=TARGET,
        target_upn="user@example.test",
        target_display_name="User",
        origin="snapshot",
        pre_state="Ready",
        requested_change=requested_change,
        outcome="succeeded",
        verification=verification,
        safe_error=safe_error,
        request_id=request_id,
    )


def test_unified_match_requested_change_and_safe_error() -> None:
    r1 = _record(requested_change="UNIQUE_STEP_XYZ", safe_error=None)
    r2 = _record(requested_change="other", safe_error="UNIQUE_ERR_ABC")
    needle1 = normalize_audit_search_needle("unique_step_xyz")
    needle2 = normalize_audit_search_needle("unique_err_abc")
    assert audit_record_text_match(r1, needle1)
    assert audit_record_text_match(r2, needle2)
    assert not audit_record_text_match(r1, needle2)


def test_distinct_steps_same_operation_not_deduplicated_in_search(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    a = _record(
        op="op-same",
        requested_change="Step A",
        verification="v1",
        request_id=None,
    )
    b = _record(
        op="op-same",
        requested_change="Step B",
        verification="v2",
        request_id=None,
    )
    path.write_text(
        json.dumps(asdict(a), separators=(",", ":")) + "\n"
        + json.dumps(asdict(b), separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )
    store = ActionAuditStore(path)
    res = store.search_records_in_tail_result(
        "op-same",
        max_rows=10,
        max_bytes_from_end=64 * 1024,
    )
    assert res.read_error is None
    assert len(res.rows) == 2
    changes = {r.requested_change for r in res.rows}
    assert changes == {"Step A", "Step B"}


def test_tail_search_no_duplicate_across_chunk_growth(tmp_path: Path) -> None:
    """First small byte window may yield no lines; growth must not double-count matches."""
    path = tmp_path / "audit.jsonl"
    rec = _record(requested_change="MARKER_FOR_TAIL")
    line = json.dumps(asdict(rec), separators=(",", ":"))
    path.write_text(line + "\n", encoding="utf-8")
    store = ActionAuditStore(path)

    class _Stub:
        def __init__(self) -> None:
            self.calls: list[int] = []

    stub = _Stub()
    orig = ActionAuditStore._parse_tail_record_line_offsets

    def _wrap(self, file_size: int, read_size: int):  # noqa: ANN001
        stub.calls.append(read_size)
        return orig(self, file_size, read_size)

    try:
        ActionAuditStore._parse_tail_record_line_offsets = _wrap  # type: ignore[method-assign]
        res = store.search_records_in_tail_result(
            "MARKER_FOR_TAIL",
            max_rows=10,
            max_bytes_from_end=8,
        )
    finally:
        ActionAuditStore._parse_tail_record_line_offsets = orig  # type: ignore[method-assign]

    assert res.read_error is None
    assert len(res.rows) == 1
    assert len(stub.calls) >= 2
    assert len(set(stub.calls)) == len(stub.calls)


def test_read_newest_first_page_result_surfaces_tail_read_error(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    path.write_text("{}\n", encoding="utf-8")

    def _boom(self, *args, **kwargs):  # noqa: ANN001
        return [], "read failed"

    monkeypatch.setattr(ActionAuditStore, "_parse_records_from_file_tail", _boom)
    store = ActionAuditStore(path)
    page = store.read_newest_first_page_result(0, 10, max_bytes_from_end=4096)
    assert page.read_error == "read failed"
    assert page.rows == ()


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_activity_search_stale_worker_ignored(qapp, qtbot, monkeypatch, tmp_path: Path) -> None:
    from mono365.ui.views import activity as activity_mod
    from mono365.ui.views.activity import ActivityView

    monkeypatch.setattr(activity_mod, "_DISK_SEARCH_DEBOUNCE_MS", 0)

    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps(asdict(_record()), separators=(",", ":")) + "\n", encoding="utf-8")
    store = ActionAuditStore(path)

    slow_started = Event()
    allow_slow_to_finish = Event()

    def slow_search(self, needle, **kwargs):  # noqa: ANN001
        if "slow" in needle.casefold():
            slow_started.set()
            assert allow_slow_to_finish.wait(timeout=10), "Timed out releasing slow search"
            row = _record(requested_change="slow-wins")
            return AuditTailSearchResult(
                rows=(row,),
                read_error=None,
                needle=needle,
                max_bytes_from_end=kwargs.get("max_bytes_from_end", 0),
                file_size=path.stat().st_size,
                tail_window_bytes=path.stat().st_size,
                history_incomplete=False,
            )
        row = _record(requested_change="fast-wins")
        return AuditTailSearchResult(
            rows=(row,),
            read_error=None,
            needle=needle,
            max_bytes_from_end=kwargs.get("max_bytes_from_end", 0),
            file_size=path.stat().st_size,
            tail_window_bytes=path.stat().st_size,
            history_incomplete=False,
        )

    monkeypatch.setattr(ActionAuditStore, "search_records_in_tail_result", slow_search)

    view = ActivityView(store)
    qtbot.addWidget(view)
    try:
        view._search.setText("slowquery")
        # Wait for the old worker to actually start; processEvents() in a tight
        # loop can finish before the QThreadPool ever schedules it on CI.
        qtbot.waitUntil(slow_started.is_set, timeout=5_000)
        view._search.setText("fastquery")
        qtbot.waitUntil(
            lambda: bool(view._disk_search_rows)
            and view._disk_search_rows[0].requested_change == "fast-wins",
            timeout=5_000,
        )
    finally:
        allow_slow_to_finish.set()

    # Deliver the slower, superseded completion after the fast search has won.
    assert QThreadPool.globalInstance().waitForDone(10_000)
    qapp.processEvents()
    assert view._disk_search_rows
    assert view._disk_search_rows[0].requested_change == "fast-wins"
