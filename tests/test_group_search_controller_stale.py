"""Stale group search completion and error handling."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.ui.group_management_state import (
    GroupSearchCompletedPayload,
    GroupSearchController,
    GroupSearchPanel,
    GroupSearchRow,
    _GroupSearchWorker,
)
from mono365.tools.group_compare import GroupCopyEligibility


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _row() -> GroupSearchRow:
    return GroupSearchRow(
        group_id="g1",
        display_name="Team",
        status_label="Static",
        eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
        supported=True,
        executable_now=True,
        classification_label="Graph copyable",
    )


def test_stale_search_completion_ignored(qapp) -> None:
    graph = MagicMock()
    graph.generation = 2
    graph.session = MagicMock(tenant_id="tenant-a")
    received: list[object] = []
    controller = GroupSearchController(graph, exchange_executable=lambda: True)
    controller.search_completed.connect(received.append)
    worker = _GroupSearchWorker(
        lambda: None,
        kind="search",
        token=1,
        generation=1,
        panel=GroupSearchPanel.ADD,
        tenant_id="tenant-a",
    )
    controller._tokens[GroupSearchPanel.ADD] = 2
    payload = GroupSearchCompletedPayload(
        panel=GroupSearchPanel.ADD,
        rows=(_row(),),
        complete=True,
        query="a",
        graph_generation=1,
        tenant_id="tenant-a",
        search_token=1,
    )
    controller._done(worker, payload)
    assert received == []


def test_stale_search_error_ignored(qapp) -> None:
    graph = MagicMock()
    graph.generation = 2
    graph.session = MagicMock(tenant_id="tenant-a")
    errors: list[tuple[object, str]] = []
    controller = GroupSearchController(graph, exchange_executable=lambda: True)
    controller.search_failed.connect(lambda panel, msg: errors.append((panel, msg)))
    worker = _GroupSearchWorker(
        lambda: None,
        kind="search",
        token=1,
        generation=1,
        panel=GroupSearchPanel.ADD,
        tenant_id="tenant-b",
    )
    controller._tokens[GroupSearchPanel.ADD] = 1
    controller._error(worker, "boom")
    assert errors == []
