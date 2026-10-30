"""Checkpoint C.1 regression tests for TAP cleanup reliability."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphNotConnectedError, GraphRequestError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.tap_cleanup import (
    attempt_tap_message_cleanup,
    cleanup_retry_eligible,
    reconcile_cleanup_records,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_cleanup_timing import next_cleanup_wake_at, timer_delay_ms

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


def _record(*, status: TapCleanupStatus = TapCleanupStatus.DUE, due: datetime | None = None) -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
        cleanup_due_at=due or (NOW - timedelta(minutes=1)),
        status=status,
    )


class _FakeResponse:
    def __init__(self, status: int, payload: dict | None = None, headers: dict | None = None) -> None:
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self) -> dict:
        return self._payload


class _FakeHttp:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.post_calls: list[dict] = []

    def get(self, url: str, **kwargs):
        return _FakeResponse(200)

    def post(self, url: str, **kwargs):
        self.post_calls.append({"url": url, **kwargs})
        return self._responses.pop(0)


class _TokenAuth:
    def acquire_access_token(self, capabilities):  # noqa: ANN001
        return "token"


def test_soft_delete_post_has_no_json_body() -> None:
    http = _FakeHttp([_FakeResponse(204)])
    client = TeamsGraphClient(_TokenAuth(), http=http)
    client.soft_delete_chat_message(
        sender_user_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
    )
    assert len(http.post_calls) == 1
    assert "json" not in http.post_calls[0]
    assert http.post_calls[0]["url"].endswith("/softDelete")


def test_missing_permission_is_pending_authorization(signed_store, monkeypatch) -> None:
    record = _record()
    signed_store.save_records((record,))

    class _Client:
        def soft_delete_chat_message(self, **kwargs):  # noqa: ANN003
            raise GraphNotConnectedError("silent token unavailable")

    monkeypatch.setattr("mono365.teams.tap_cleanup.TeamsGraphClient", lambda _auth: _Client())
    updated = attempt_tap_message_cleanup(
        store=signed_store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.PENDING_AUTHORIZATION


def test_premature_manual_retry_rejected(signed_store, monkeypatch) -> None:
    future = NOW + timedelta(hours=2)
    record = _record(status=TapCleanupStatus.DUE, due=future)
    signed_store.save_records((record,))
    called = False

    def fail(**kwargs):  # noqa: ANN003
        nonlocal called
        called = True

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: type("C", (), {"soft_delete_chat_message": fail})(),
    )
    result = attempt_tap_message_cleanup(
        store=signed_store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert result.cleanup_due_at == future
    assert not called
    assert not cleanup_retry_eligible(record, now=NOW)


def test_http_429_sets_retry_not_before_without_sleep(signed_store, monkeypatch) -> None:
    record = _record()
    signed_store.save_records((record,))

    class _Client:
        def soft_delete_chat_message(self, **kwargs):  # noqa: ANN003
            raise GraphRequestError(
                GraphErrorDetails(
                    status=429,
                    code="TooManyRequests",
                    message="Slow down",
                    retry_after=30.0,
                    retries=0,
                )
            )

    monkeypatch.setattr("mono365.teams.tap_cleanup.TeamsGraphClient", lambda _auth: _Client())
    updated = attempt_tap_message_cleanup(
        store=signed_store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.retry_not_before is not None
    assert updated.retry_not_before >= NOW + timedelta(seconds=29)
    assert updated.status is TapCleanupStatus.DUE


def test_tampered_record_is_skipped_on_load(signed_store) -> None:
    record = _record(status=TapCleanupStatus.SCHEDULED, due=NOW + timedelta(hours=1))
    signed_store.save_records((record,))
    payload = json.loads(signed_store.path.read_text(encoding="utf-8"))
    payload["records"][0]["integrity"] = "deadbeef"
    signed_store.path.write_text(json.dumps(payload), encoding="utf-8")
    assert signed_store.load_records() == ()


def test_malformed_record_does_not_drop_valid_neighbor(signed_store) -> None:
    good = _record(status=TapCleanupStatus.SCHEDULED, due=NOW + timedelta(hours=1))
    signed_store.save_records((good,))
    payload = json.loads(signed_store.path.read_text(encoding="utf-8"))
    payload["records"].append({"record_id": "not-a-uuid", "status": "scheduled"})
    signed_store.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    loaded = signed_store.load_records()
    assert len(loaded) == 1
    assert loaded[0].record_id == good.record_id


def test_concurrent_upserts_preserve_both_records(signed_store) -> None:
    first = _record(status=TapCleanupStatus.SCHEDULED, due=NOW + timedelta(hours=1))
    second = TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id="1700000000002",
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.SCHEDULED,
    )
    errors: list[Exception] = []

    def write(record: TapMessageCleanupRecord) -> None:
        try:
            signed_store.upsert(record)
        except Exception as error:
            errors.append(error)

    threads = [
        threading.Thread(target=write, args=(first,)),
        threading.Thread(target=write, args=(second,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    ids = {item.record_id for item in signed_store.load_records()}
    assert first.record_id in ids
    assert second.record_id in ids


def test_next_cleanup_wake_at_scheduled_future() -> None:
    future = NOW + timedelta(minutes=15)
    records = (_record(status=TapCleanupStatus.SCHEDULED, due=future),)
    wake = next_cleanup_wake_at(records, session=_session(), now=NOW)
    assert wake == future
    assert timer_delay_ms(wake_at=future, now=NOW) == 15 * 60 * 1000


def test_reconcile_on_startup_marks_overdue_due(signed_store) -> None:
    overdue = _record(status=TapCleanupStatus.SCHEDULED, due=NOW - timedelta(minutes=1))
    signed_store.save_records((overdue,))
    reconcile_cleanup_records(signed_store, now=NOW)
    loaded = signed_store.load_records()[0]
    assert loaded.status is TapCleanupStatus.DUE


def test_completed_record_not_deleted_again(signed_store, monkeypatch) -> None:
    record = _record(status=TapCleanupStatus.COMPLETED)
    signed_store.save_records((record,))
    called = False

    def fail(**kwargs):  # noqa: ANN003
        nonlocal called
        called = True

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: type("C", (), {"soft_delete_chat_message": fail})(),
    )
    result = attempt_tap_message_cleanup(
        store=signed_store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert result.status is TapCleanupStatus.COMPLETED
    assert not called
