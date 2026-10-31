"""Checkpoint C.2: scheduler integration and shared cleanup store."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from mono365.core.paths import AppPaths
from mono365.graph.auth_mode import AuthProvider, GraphAuthMode
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnection, GraphConnectionState, GraphSession, OperatorIdentity
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.ui.credential_result import CredentialCreatedDialog
from mono365.ui.tap_cleanup_registration import TapCleanupRegistrationNotifier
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


def test_isolated_app_paths_use_separate_cleanup_files(tmp_path) -> None:
    paths_a = AppPaths(tmp_path / "alpha")
    paths_b = AppPaths(tmp_path / "beta")
    paths_a.ensure_directories()
    paths_b.ensure_directories()
    store_a = TapMessageCleanupStore(paths_a.teams_tap_cleanup_file)
    store_b = TapMessageCleanupStore(paths_b.teams_tap_cleanup_file)
    due = NOW + timedelta(hours=1)
    store_a.save_records((_record(status=TapCleanupStatus.SCHEDULED, due=due),))
    assert store_a.load_records()
    assert store_b.load_records() == ()
    assert store_a.path != store_b.path


def test_credential_dialog_forwards_shared_cleanup_store(qapp, signed_store, monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _StubShareDialog:
        def __init__(self, *args, **kwargs) -> None:
            captured["cleanup_store"] = kwargs.get("cleanup_store")

        def exec(self) -> int:
            return 0

    monkeypatch.setattr(
        "mono365.ui.teams_tap_share_dialog.TeamsTapShareDialog",
        _StubShareDialog,
    )
    from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind

    tap = EphemeralCredential(
        operation_id="op",
        target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        target_upn="u@contoso.com",
        target_display_name="U",
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value="SYNTH-TAP",
        expires_at=NOW + timedelta(hours=1),
    )
    service = MagicMock()
    service.session = _session()
    dialog = CredentialCreatedDialog(
        (tap,),
        graph_session_service=service,
        cleanup_store=signed_store,
    )
    dialog._open_teams_share()
    assert captured.get("cleanup_store") is signed_store


def test_tampered_completed_to_due_rejected_on_load(signed_store) -> None:
    record = _record(status=TapCleanupStatus.COMPLETED, due=NOW - timedelta(minutes=1))
    signed_store.save_records((record,))
    payload = json.loads(signed_store.path.read_text(encoding="utf-8"))
    payload["records"][0]["status"] = TapCleanupStatus.DUE.value
    signed_store.path.write_text(json.dumps(payload), encoding="utf-8")
    assert signed_store.load_records() == ()


def test_tampered_retry_not_before_rejected_on_load(signed_store) -> None:
    record = _record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1))
    signed_store.save_records((record,))
    payload = json.loads(signed_store.path.read_text(encoding="utf-8"))
    future = (NOW + timedelta(hours=1)).isoformat()
    payload["records"][0]["retry_not_before"] = future
    signed_store.path.write_text(json.dumps(payload), encoding="utf-8")
    assert signed_store.load_records() == ()


def test_schedule_registered_arms_timer_when_store_was_empty(
    qapp,
    signed_store,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_runner.run_due_tap_message_cleanups",
        lambda **kwargs: 0,
    )
    monkeypatch.setattr(
        "mono365.ui.tap_cleanup_scheduler.run_due_tap_message_cleanups",
        lambda **kwargs: 0,
    )
    session = _session()
    service = MagicMock()
    service.session = session
    service.generation = 1
    service._auth = MagicMock()
    scheduler = TapCleanupScheduler(service, store=signed_store)
    pool = scheduler._pool
    notifier = TapCleanupRegistrationNotifier()
    notifier.schedule_registered.connect(scheduler.on_schedule_registered)
    scheduler.handle_connection(_connection(session))
    pool.waitForDone(3000)
    qapp.processEvents()
    assert not scheduler._timer.isActive()

    future = datetime.now(timezone.utc) + timedelta(hours=2)
    signed_store.save_records((_record(status=TapCleanupStatus.SCHEDULED, due=future),))
    notifier.notify_schedule_registered()
    qapp.processEvents()
    assert scheduler._timer.isActive()
    assert scheduler._timer.remainingTime() > 0


def test_arm_timer_suppressed_while_background_run_active(
    qapp,
    signed_store,
) -> None:
    session = _session()
    service = MagicMock()
    service.session = session
    service.generation = 1
    scheduler = TapCleanupScheduler(service, store=signed_store)
    scheduler._armed = True
    scheduler._run_active = True
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    signed_store.save_records((_record(status=TapCleanupStatus.SCHEDULED, due=future),))
    timer_starts: list[int] = []
    original_start = scheduler._timer.start

    def track_start(delay_ms: int) -> None:
        timer_starts.append(delay_ms)
        original_start(delay_ms)

    scheduler._timer.start = track_start  # type: ignore[method-assign]
    for _ in range(40):
        scheduler._arm_timer()
        scheduler._on_timer()
        qapp.processEvents()
    assert timer_starts == []
    scheduler._run_active = False
    scheduler._arm_timer()
    assert len(timer_starts) == 1
    assert timer_starts[0] >= 50


def test_due_cleanup_pass_completes_and_reschedules_timer(
    qapp,
    signed_store,
    monkeypatch,
) -> None:
    run_calls: list[int] = []

    def fake_run(**kwargs):  # noqa: ANN003
        run_calls.append(1)
        store = kwargs["store"]
        updated: list[TapMessageCleanupRecord] = []
        for record in store.load_records():
            if record.status is TapCleanupStatus.DUE:
                updated.append(
                    TapMessageCleanupRecord(
                        record_id=record.record_id,
                        tenant_id=record.tenant_id,
                        sender_object_id=record.sender_object_id,
                        chat_id=record.chat_id,
                        message_id=record.message_id,
                        cleanup_due_at=record.cleanup_due_at,
                        status=TapCleanupStatus.COMPLETED,
                        attempt_count=record.attempt_count,
                        last_error_category=record.last_error_category,
                        retry_not_before=record.retry_not_before,
                    )
                )
            else:
                updated.append(record)
        store.save_records(tuple(updated))
        return 1

    monkeypatch.setattr(
        "mono365.ui.tap_cleanup_scheduler.run_due_tap_message_cleanups",
        fake_run,
    )

    def sync_pool_start(worker) -> None:  # noqa: ANN001
        worker.run()

    session = _session()
    service = MagicMock()
    service.session = session
    service.generation = 1
    service._auth = MagicMock()
    pool = QThreadPool()
    pool.setMaxThreadCount(1)
    pool.start = sync_pool_start  # type: ignore[method-assign]
    future = datetime.now(timezone.utc) + timedelta(hours=2)
    signed_store.save_records(
        (
            _record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1)),
            _record(status=TapCleanupStatus.SCHEDULED, due=future),
        )
    )
    scheduler = TapCleanupScheduler(service, store=signed_store, thread_pool=pool)
    scheduler.handle_connection(_connection(session))
    qapp.processEvents()
    assert run_calls == [1]
    assert not scheduler._run_active
    assert scheduler._timer.isActive()
    assert scheduler._timer.remainingTime() >= 50


def test_scheduler_stops_timer_on_sign_out_while_worker_pending(
    qapp,
    signed_store,
    monkeypatch,
) -> None:
    release = threading.Event()
    started = threading.Event()

    def slow_run(**kwargs):  # noqa: ANN003
        started.set()
        release.wait(timeout=5)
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
    signed_store.save_records(
        (_record(status=TapCleanupStatus.DUE, due=NOW - timedelta(minutes=1)),)
    )
    scheduler = TapCleanupScheduler(service, store=signed_store, thread_pool=pool)
    scheduler.handle_connection(_connection(session))
    assert started.wait(timeout=2)
    scheduler.stop()
    assert not scheduler._armed
    assert not scheduler._timer.isActive()
    release.set()
    pool.waitForDone(5000)
    qapp.processEvents()
