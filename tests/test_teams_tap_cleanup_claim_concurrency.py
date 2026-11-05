"""Concurrent TAP cleanup claims (scheduled vs manual)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup
from mono365.teams.tap_cleanup_claim import (
    TapCleanupClaimOutcome,
    claim_tap_message_cleanup,
    execution_snapshot_from_record,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CHAT_ID = "19:peer@thread.v2"
MESSAGE_ID = "1700000000000"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def signed_store(tmp_path, monkeypatch):
    key_path = tmp_path / "signing.key"
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_integrity.cleanup_signing_key_path",
        lambda: key_path,
    )
    return TapMessageCleanupStore(tmp_path / "cleanup.json")


class _TokenAuth:
    def acquire_access_token(self, capabilities):  # noqa: ANN001
        return "synthetic-token"


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.TEAMS_CHAT_READWRITE,
            }
        ),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _record(*, status: TapCleanupStatus = TapCleanupStatus.DUE) -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
        cleanup_due_at=NOW - timedelta(minutes=1),
        status=status,
        tap_slots=(
            TapCleanupTapSlot(
                user_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                authentication_method_id="dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            ),
        ),
    )


def test_concurrent_claims_allow_only_one_attempt_increment(signed_store) -> None:
    record = _record()
    signed_store.upsert(record)
    snapshot = execution_snapshot_from_record(record)
    session = _session()
    barrier = threading.Barrier(2)
    results: list = []

    def worker() -> None:
        barrier.wait()
        results.append(
            claim_tap_message_cleanup(
                signed_store,
                session=session,
                snapshot=snapshot,
                allow_before_due_at=True,
                now=NOW,
            )
        )

    threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    claimed = [item for item in results if item.outcome is TapCleanupClaimOutcome.CLAIMED]
    blocked = [
        item
        for item in results
        if item.outcome
        in {TapCleanupClaimOutcome.STALE, TapCleanupClaimOutcome.IN_PROGRESS}
    ]
    assert len(claimed) == 1
    assert len(blocked) == 1
    final = signed_store.get(record.record_id)
    assert final is not None
    assert final.attempt_count == 1
    assert final.status is TapCleanupStatus.IN_PROGRESS


def test_concurrent_attempt_cleanup_issues_one_graph_delete(
    signed_store,
    monkeypatch,
) -> None:
    from mono365.teams.messaging import TeamsGraphMessageResult

    record = _record()
    signed_store.upsert(record)
    delete_calls: list[str] = []
    lock = threading.Lock()

    class _FakeTeams:
        def soft_delete_chat_message(self, *, message_id: str, **_kwargs):
            with lock:
                delete_calls.append(message_id)
            return TeamsGraphMessageResult(
                http_status=204,
                message_id=message_id,
                request_id="req",
            )

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: _FakeTeams(),
    )
    session = _session()
    barrier = threading.Barrier(2)

    def worker() -> None:
        barrier.wait()
        attempt_tap_message_cleanup(
            store=signed_store,
            session=session,
            auth=_TokenAuth(),
            record=record,
            now=NOW,
            allow_before_due_at=True,
        )

    threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(delete_calls) == 1
    assert delete_calls[0] == MESSAGE_ID


def test_in_flight_claim_blocks_second_graph_delete(
    signed_store,
    monkeypatch,
) -> None:
    from mono365.teams.messaging import TeamsGraphMessageResult

    record = _record()
    signed_store.upsert(record)
    delete_calls: list[str] = []
    delete_started = threading.Event()
    allow_delete = threading.Event()

    class _BlockingTeams:
        def soft_delete_chat_message(self, *, message_id: str, **_kwargs):
            delete_started.set()
            allow_delete.wait(timeout=5)
            delete_calls.append(message_id)
            return TeamsGraphMessageResult(
                http_status=204,
                message_id=message_id,
                request_id="req",
            )

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: _BlockingTeams(),
    )
    session = _session()
    errors: list[BaseException] = []

    def worker_a() -> None:
        try:
            attempt_tap_message_cleanup(
                store=signed_store,
                session=session,
                auth=_TokenAuth(),
                record=record,
                now=NOW,
                allow_before_due_at=True,
            )
        except BaseException as error:
            errors.append(error)

    def worker_b() -> None:
        delete_started.wait(timeout=5)
        fresh = signed_store.get(record.record_id)
        assert fresh is not None
        try:
            attempt_tap_message_cleanup(
                store=signed_store,
                session=session,
                auth=_TokenAuth(),
                record=fresh,
                now=NOW,
                allow_before_due_at=True,
            )
        except BaseException as error:
            errors.append(error)

    thread_a = threading.Thread(target=worker_a)
    thread_b = threading.Thread(target=worker_b)
    thread_a.start()
    thread_b.start()
    thread_b.join(timeout=10)
    assert delete_started.is_set()
    assert delete_calls == []
    allow_delete.set()
    thread_a.join(timeout=10)
    assert not errors
    assert len(delete_calls) == 1


def test_finalize_does_not_overwrite_newer_attempt_count(signed_store) -> None:
    from mono365.teams.tap_cleanup_claim import finalize_tap_message_cleanup_claim

    record = _record()
    claimed = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=1,
        tap_slots=record.tap_slots,
        active_claim_token="11111111-1111-4111-8111-111111111111",
        claim_started_at=NOW,
    )
    signed_store.upsert(claimed)
    bumped = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=2,
        tap_slots=record.tap_slots,
        active_claim_token="22222222-2222-4222-8222-222222222222",
        claim_started_at=NOW,
    )
    signed_store.upsert(bumped)
    stale_finalize = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=TapCleanupStatus.COMPLETED,
        attempt_count=1,
        tap_slots=record.tap_slots,
    )
    result = finalize_tap_message_cleanup_claim(
        signed_store,
        record_id=record.record_id,
        claimed_attempt_count=1,
        claim_token="11111111-1111-4111-8111-111111111111",
        session=_session(),
        finalize=stale_finalize,
    )
    assert result.attempt_count == 2
    assert result.status is TapCleanupStatus.IN_PROGRESS


def test_orphaned_in_progress_claim_becomes_uncertain(signed_store) -> None:
    from mono365.teams.tap_cleanup_claim import reconcile_orphaned_in_progress_claims

    record = _record(status=TapCleanupStatus.IN_PROGRESS)
    record = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=1,
        tap_slots=record.tap_slots,
        active_claim_token="33333333-3333-4333-8333-333333333333",
        claim_started_at=NOW - timedelta(minutes=60),
    )
    signed_store.upsert(record)
    count = reconcile_orphaned_in_progress_claims(signed_store, now=NOW)
    assert count == 1
    loaded = signed_store.get(record.record_id)
    assert loaded is not None
    assert loaded.status is TapCleanupStatus.UNCERTAIN
    assert loaded.active_claim_token is None
