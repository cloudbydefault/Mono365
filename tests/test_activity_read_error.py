"""Activity read failure vs missing file."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import AuditPageReadResult, ActionAuditStore
from mono365.ui.views.activity import ActivityView

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_read_error_not_shown_as_empty_history(qapp: QApplication, tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    path.write_text("{}\n", encoding="utf-8")

    def _fail_read(*_args, **_kwargs) -> AuditPageReadResult:
        return AuditPageReadResult(
            rows=(),
            offset=0,
            page_size=1,
            has_more=False,
            read_error="simulated read failure",
            file_missing=False,
            file_empty=False,
            history_incomplete=False,
        )

    with patch.object(ActionAuditStore, "read_newest_first_page_result", _fail_read):
        view = ActivityView(ActionAuditStore(path))
        view.refresh()
        pool = QThreadPool.globalInstance()
        for _ in range(200):
            pool.waitForDone(20)
            qapp.processEvents()
            if view._read_error is not None:
                break
        assert view._read_error == "simulated read failure"
        assert view._file_missing is False
