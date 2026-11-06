"""Activity view filter edge cases."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

import pytest
from PyQt6.QtCore import QDate, QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import ActionAuditStore, AuditRecord
from mono365.actions.definitions import ACTION_RESET_PASSWORD
from mono365.ui.views.activity import ActivityView, _qdate_to_date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 31, 12, 0)


def _record(*, completed_at: str) -> AuditRecord:
    return AuditRecord(
        operation_id="op-1",
        action_id=ACTION_RESET_PASSWORD,
        action_label="Reset password",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        operator_upn="admin@example.test",
        started_at=NOW.isoformat(),
        completed_at=completed_at,
        target_object_id=TARGET,
        target_upn="user@example.test",
        target_display_name="User",
        origin="snapshot",
        pre_state="Ready",
        requested_change="Reset password",
        outcome="succeeded",
        verification="verified_success",
        safe_error=None,
        request_id="req-1",
    )


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_date_filter_excludes_unparseable_completed_at(qapp: QApplication) -> None:
    view = ActivityView(ActionAuditStore(Path("/nonexistent/audit.jsonl")))
    view._buffer = [_record(completed_at="not-a-valid-iso-prefix")]
    view._date_from_set = True
    view._date_to_set = True
    view._date_from.setDate(QDate(2026, 10, 1))
    view._date_to.setDate(QDate(2026, 10, 31))
    assert view._filtered_records() == []


def test_qdate_to_date_maps_components() -> None:
    qd = QDate(2026, 5, 15)
    assert _qdate_to_date(qd) == date(2026, 5, 15)
