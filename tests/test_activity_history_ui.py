"""Activity history: persistence when opening the section and JSONL resilience."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import AuditRecord
from mono365.actions.definitions import ACTION_RESET_PASSWORD
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.main_window import MainWindow
from mono365.ui.table_column_layout import reset_table_layout_settings_cache

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 31, 12, 0)

# Same shape as tests.test_action_audit_reader._valid_payload (required audit fields).


def _valid_audit_dict(*, operation_id: str = "op-main") -> dict[str, object]:
    record = AuditRecord(
        operation_id=operation_id,
        action_id=ACTION_RESET_PASSWORD,
        action_label="Reset password",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        operator_upn="admin@example.test",
        started_at=NOW.isoformat(),
        completed_at=NOW.isoformat(),
        target_object_id=TARGET,
        target_upn="persist-user@example.test",
        target_display_name="Persist User",
        origin="snapshot",
        pre_state="Ready",
        requested_change="Reset password",
        outcome="succeeded",
        verification="verified_success",
        safe_error=None,
        request_id="req-persist-1",
    )
    return asdict(record)


def _drain_async(view, qapp: QApplication, *, expect_items: bool = True) -> None:
    pool = QThreadPool.globalInstance()
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        pool.waitForDone(50)
        qapp.processEvents()
        if expect_items and view._tree.topLevelItemCount() > 0:
            return
        if not expect_items and not view._load_busy:
            return
    if expect_items:
        assert view._tree.topLevelItemCount() > 0, "activity tree did not populate"


def _tree_plain_text(tree) -> str:
    chunks: list[str] = []

    def walk(item) -> None:
        for col in range(tree.columnCount()):
            chunks.append(item.text(col))
        for i in range(item.childCount()):
            walk(item.child(i))

    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i))
    return " ".join(chunks)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_activity_loads_persisted_audit_when_section_opened(tmp_path: Path, qapp: QApplication) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    audit_path = paths.activity_audit_file
    payload = _valid_audit_dict(operation_id="op-restart-visible")
    audit_path.write_text(
        json.dumps(payload, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    window = MainWindow(paths, SettingsStore(paths.settings_file))
    try:
        window.navigate_to("activity")
        _drain_async(window._activity_view, qapp)
        text = _tree_plain_text(window._activity_view._tree)
        assert "op-restart-visible" in text
        assert "persist-user@example.test" in text
    finally:
        window.close()
        reset_table_layout_settings_cache()


def test_activity_skips_malformed_jsonl_without_truncating(tmp_path: Path, qapp: QApplication) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    audit_path = paths.activity_audit_file
    good = json.dumps(
        _valid_audit_dict(operation_id="op-after-bad-line"),
        separators=(",", ":"),
    )
    audit_path.write_text("{not-json\n" + good + "\n", encoding="utf-8")

    window = MainWindow(paths, SettingsStore(paths.settings_file))
    try:
        window.navigate_to("activity")
        _drain_async(window._activity_view, qapp)
        text = _tree_plain_text(window._activity_view._tree)
        assert "op-after-bad-line" in text
        # File still contains the bad line (viewer must not truncate on parse failure)
        raw = audit_path.read_text(encoding="utf-8")
        assert "{not-json" in raw
    finally:
        window.close()
        reset_table_layout_settings_cache()
