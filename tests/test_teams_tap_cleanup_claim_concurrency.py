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
    stale = [item for item in results if item.outcome is TapCleanupClaimOutcome.STALE]
    assert len(claimed) == 1
    assert len(stale) == 1
    final = signed_store.get(record.record_id)
    assert final is not None
    assert final.attempt_count == 1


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
