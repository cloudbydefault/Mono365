"""AuditPageReadResult and single-pass pagination."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from mono365.actions.audit import ActionAuditStore, AuditRecord
from mono365.actions.definitions import ACTION_RESET_PASSWORD

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 31, 12, 0)


def _record(op_suffix: str) -> AuditRecord:
    return AuditRecord(
        operation_id=f"op-{op_suffix}",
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
        requested_change="Reset password",
        outcome="succeeded",
        verification="verified_success",
        safe_error=None,
        request_id=f"req-{op_suffix}",
    )


def test_read_newest_first_page_result_has_more_without_second_scan(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    lines = [json.dumps(asdict(_record(str(i))), separators=(",", ":")) for i in range(3)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    store = ActionAuditStore(path)
    first = store.read_newest_first_page_result(0, 1, max_bytes_from_end=64 * 1024)
    assert len(first.rows) == 1
    assert first.rows[0].operation_id == "op-2"
    assert first.has_more is True


def test_search_records_in_tail_finds_match(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    old = _record("old")
    new = _record("new")
    path.write_text(
        json.dumps(asdict(old), separators=(",", ":"))
        + "\n"
        + json.dumps(asdict(new), separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )
    store = ActionAuditStore(path)
    hits = store.search_records_in_tail("op-old", max_rows=10, max_bytes_from_end=4096)
    assert len(hits) == 1
    assert hits[0].operation_id == "op-old"
