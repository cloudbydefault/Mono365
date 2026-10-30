"""Checkpoint C.3: scheduler backoff, reconnect, and legacy integrity diagnostics."""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365.graph.auth_mode import AuthProvider, GraphAuthMode
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnection, GraphConnectionState, GraphSession, OperatorIdentity
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_pass_backoff import (
    apply_stalled_pass_backoff,
    scheduler_pass_backoff_seconds,
)
from mono365.teams.tap_cleanup_runner import run_due_tap_message_cleanups
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.ui.tap_cleanup_scheduler import TapCleanupScheduler

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CHAT_ID = "19:peer@thread.v2"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def signed_store(tmp_path, monkeypatch):
    key_path = tmp_path / "signing.key"
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_integrity.cleanup_signing_key_path",
        lambda: key_path,
    )
    return TapMessageCleanupStore(tmp_path / "cleanup.json")


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.SIGN_IN, GraphCapability.TEAMS_CHAT_READWRITE}),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _record(*, status: TapCleanupStatus, due: datetime) -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id="1700000000000",
        cleanup_due_at=due,
        status=status,
    )


def _connection(session: GraphSession) -> GraphConnection:
    return GraphConnection(
        GraphConnectionState.CONNECTED,
        session.tenant_id,
        session,
        auth_mode=GraphAuthMode.DEPLOYMENT,
    )


def test_stalled_pass_applies_retry_not_before(signed_store, monkeypatch) -> None:
    record = _record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1))
    signed_store.save_records((record,))

    def boom(**kwargs):  # noqa: ANN003
        raise RuntimeError("synthetic stuck attempt")

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_runner.attempt_tap_message_cleanup",
        boom,
    )
    session = _session()
    run_due_tap_message_cleanups(
        session=session,
        auth=MagicMock(),
        store=signed_store,
        now=NOW,
    )
    loaded = signed_store.get(record.record_id)
    assert loaded is not None
    assert loaded.retry_not_before is not None
    assert loaded.retry_not_before >= NOW + timedelta(
        seconds=scheduler_pass_backoff_seconds(attempt_count=0) - 1
    )


def test_stalled_pass_preserves_existing_graph_retry_deadline(signed_store) -> None:
    graph_retry = NOW + timedelta(hours=2)
    record = TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id="1700000000000",
        cleanup_due_at=NOW - timedelta(minutes=1),
        status=TapCleanupStatus.DUE,
        retry_not_before=graph_retry,
    )
    signed_store.save_records((record,))
    apply_stalled_pass_backoff(
        signed_store,
        session=_session(),
        now=NOW,
    )
    loaded = signed_store.get(record.record_id)
    assert loaded is not None
    assert loaded.retry_not_before == graph_retry


def test_stuck_due_record_does_not_spin_workers(
    qapp,
    signed_store,
    monkeypatch,
) -> None:
    signed_store.save_records(
        (_record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1)),)
    )
    run_calls: list[float] = []

    def counting_run(**kwargs):  # noqa: ANN003
        run_calls.append(time.monotonic())
        return run_due_tap_message_cleanups(**kwargs)

    monkeypatch.setattr(
        "mono365.ui.tap_cleanup_scheduler.run_due_tap_message_cleanups",
        counting_run,
    )

    def boom(**kwargs):  # noqa: ANN003
        raise RuntimeError("synthetic stuck attempt")

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_runner.attempt_tap_message_cleanup",
        boom,
    )

    session = _session()
    service = MagicMock()
    service.session = session
    service.generation = 1
    service._auth = MagicMock()
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    scheduler = TapCleanupScheduler(service, store=signed_store, thread_pool=pool)
    scheduler.handle_connection(_connection(session))
    deadline = time.monotonic() + 0.75
    while time.monotonic() < deadline:
        qapp.processEvents()
        if pool.waitForDone(10):
            break
        time.sleep(0.02)
    pool.waitForDone(5000)
    qapp.processEvents()
    assert len(run_calls) == 1
    assert scheduler._timer.isActive()
    assert scheduler._timer.remainingTime() > 1000


def test_legacy_integrity_failure_logs_clear_diagnostic(
    signed_store,
    caplog,
) -> None:
    record = _record(status=TapCleanupStatus.SCHEDULED, due=NOW + timedelta(hours=1))
    signed_store.save_records((record,))
    payload = __import__("json").loads(signed_store.path.read_text(encoding="utf-8"))
    payload["records"][0]["integrity"] = "deadbeef"
    signed_store.path.write_text(__import__("json").dumps(payload), encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert signed_store.load_records() == ()
    assert any("mutable-field HMAC" in message for message in caplog.messages)
    assert any(record.record_id in message for message in caplog.messages)


def test_reconnect_after_sign_out_resumes_timer_when_stale_worker_finishes(
    qtbot,
    qapp,
    signed_store,
    monkeypatch,
) -> None:
    release = threading.Event()
    entered: list[int] = []
    ui_refresh_count = 0

    def slow_run(**kwargs):  # noqa: ANN003
        entered.append(1)
        release.wait(timeout=5)
        apply_stalled_pass_backoff(
            kwargs["store"],
            session=kwargs["session"],
        )
        return 0

    monkeypatch.setattr(
        "mono365.ui.tap_cleanup_scheduler.run_due_tap_message_cleanups",
        slow_run,
    )

    session = _session()
    service = MagicMock()
    service.session = session
    service.generation = 1
    service._auth = MagicMock()
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    future = datetime.now(timezone.utc) + timedelta(hours=3)
    signed_store.save_records(
        (
            _record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1)),
            _record(status=TapCleanupStatus.SCHEDULED, due=future),
        )
    )
    scheduler = TapCleanupScheduler(service, store=signed_store, thread_pool=pool)

    def on_records_changed() -> None:
        nonlocal ui_refresh_count
        ui_refresh_count += 1

    scheduler.records_changed.connect(on_records_changed)
    scheduler.handle_connection(_connection(session))
    qtbot.waitUntil(lambda: entered == [1], timeout=3000)
    assert scheduler._run_active

    scheduler.stop()
    service.generation = 2
    scheduler.handle_connection(_connection(session))
    assert scheduler._run_active

    release.set()
    qtbot.waitUntil(
        lambda: not scheduler._run_active and scheduler._timer.isActive(),
        timeout=5000,
    )
    assert ui_refresh_count == 0


def test_stale_generation_worker_skips_run_due_before_execution(
    qtbot,
    qapp,
    signed_store,
    monkeypatch,
) -> None:
    executions: list[int] = []

    def track_run(**kwargs):  # noqa: ANN003
        executions.append(1)
        apply_stalled_pass_backoff(
            kwargs["store"],
            session=kwargs["session"],
        )
        return 0

    monkeypatch.setattr(
        "mono365.ui.tap_cleanup_scheduler.run_due_tap_message_cleanups",
        track_run,
    )

    class _HoldingPool:
        def __init__(self) -> None:
            self._pending = None

        def setMaxThreadCount(self, _count: int) -> None:
            return None

        def start(self, worker) -> None:  # noqa: ANN001
            self._pending = worker

        def flush(self) -> None:
            if self._pending is None:
                return
            worker = self._pending
            self._pending = None
            worker.run()

    session = _session()
    service = MagicMock()
    service.session = session
    service.generation = 1
    service._auth = MagicMock()
    pool = _HoldingPool()
    signed_store.save_records(
        (_record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1)),)
    )
    scheduler = TapCleanupScheduler(service, store=signed_store, thread_pool=pool)
    scheduler.handle_connection(_connection(session))
    assert pool._pending is not None

    service.generation = 2
    pool.flush()
    assert executions == []
    for _ in range(100):
        qapp.processEvents()
        if pool._pending is not None:
            break
    assert pool._pending is not None
    pool.flush()
    assert executions == [1]
    for _ in range(200):
        qapp.processEvents()
        if not scheduler._run_active:
            break
    assert not scheduler._run_active
