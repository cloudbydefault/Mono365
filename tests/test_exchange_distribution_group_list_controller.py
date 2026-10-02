"""Async Show all distribution list loading."""

from __future__ import annotations

import os
import time
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import ExchangeSessionStatus
from mono365.ui.exchange_distribution_group_search_state import (
    ExchangeDistributionGroupSearchController,
    ExchangeDistributionGroupSearchPayload,
)
from tests.distribution_group_delegation_fakes import DL_ID, seed_distribution_groups
from tests.shared_mailbox_delegation_fakes import FakeWorker
from tests.test_exchange_delegate_search_ui import TENANT, TENANT_B, _connected_exchange


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_load_all_groups_emits_results(qapp, monkeypatch) -> None:
    from mono365.exchange.distribution_group_permissions import list_distribution_groups

    worker = FakeWorker()
    seed_distribution_groups(worker)
    monkeypatch.setattr(
        "mono365.ui.exchange_distribution_group_search_state.list_distribution_groups",
        lambda client: list_distribution_groups(worker),
    )
    exchange = _connected_exchange()
    exchange.worker_client.return_value = worker
    controller = ExchangeDistributionGroupSearchController(exchange)
    payloads: list[ExchangeDistributionGroupSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.load_all_groups()
    for _ in range(50):
        QApplication.processEvents()
        if payloads:
            break
        QTest.qWait(10)
    assert payloads
    assert payloads[0].list_all is True
    assert any(item.exchange_identity == DL_ID for item in payloads[0].candidates)


def test_load_all_stale_token_ignored(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.ui.exchange_distribution_group_search_state.list_distribution_groups",
        lambda worker: (),
    )
    exchange = _connected_exchange()
    controller = ExchangeDistributionGroupSearchController(exchange)
    payloads: list[ExchangeDistributionGroupSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.load_all_groups()
    controller.invalidate_pending()
    for _ in range(30):
        QApplication.processEvents()
        QTest.qWait(10)
    assert payloads == []


def test_load_all_epoch_change_ignored(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.ui.exchange_distribution_group_search_state.list_distribution_groups",
        lambda worker: (),
    )
    exchange = _connected_exchange(epoch=1)
    controller = ExchangeDistributionGroupSearchController(exchange)
    payloads: list[ExchangeDistributionGroupSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.load_all_groups()
    exchange.lifecycle_epoch = 2
    for _ in range(30):
        QApplication.processEvents()
        QTest.qWait(10)
    assert payloads == []


def test_load_all_tenant_change_ignored(qapp, monkeypatch) -> None:
    def slow_list(worker):
        time.sleep(0.15)
        return ()

    monkeypatch.setattr(
        "mono365.ui.exchange_distribution_group_search_state.list_distribution_groups",
        slow_list,
    )
    exchange = _connected_exchange(tenant_id=TENANT)
    controller = ExchangeDistributionGroupSearchController(exchange)
    payloads: list[ExchangeDistributionGroupSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.load_all_groups()
    exchange.state.bound_graph_tenant_id = TENANT_B
    for _ in range(80):
        QApplication.processEvents()
        QTest.qWait(10)
    assert payloads == []


def test_load_all_disconnect_ignored(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.ui.exchange_distribution_group_search_state.list_distribution_groups",
        lambda worker: (),
    )
    exchange = _connected_exchange()
    controller = ExchangeDistributionGroupSearchController(exchange)
    payloads: list[ExchangeDistributionGroupSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.load_all_groups()
    exchange.state.status = ExchangeSessionStatus.DISCONNECTED
    for _ in range(30):
        QApplication.processEvents()
        QTest.qWait(10)
    assert payloads == []


def test_load_all_failure_surfaces_message(qapp, monkeypatch) -> None:
    def failing_list(worker):
        raise ExchangeError("The user does not have sufficient permissions.")

    monkeypatch.setattr(
        "mono365.ui.exchange_distribution_group_search_state.list_distribution_groups",
        failing_list,
    )
    exchange = _connected_exchange()
    controller = ExchangeDistributionGroupSearchController(exchange)
    errors: list[str] = []
    controller.search_failed.connect(errors.append)
    controller.load_all_groups()
    for _ in range(50):
        QApplication.processEvents()
        if errors:
            break
        QTest.qWait(10)
    assert errors
    assert "permission" in errors[0].casefold()
