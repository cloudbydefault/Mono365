"""Checkpoint C: Teams TAP message expiration cleanup."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphPermissionError,
)
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.messaging import TeamsGraphClient, TeamsGraphMessageResult
from mono365.teams.tap_cleanup import (
    attempt_tap_message_cleanup,
    cleanup_retry_eligible,
    reconcile_cleanup_records,
    record_matches_session,
)
from mono365.teams.tap_cleanup_models import (
    TapCleanupErrorCategory,
    TapCleanupStatus,
    TapMessageCleanupRecord,
    latest_tap_expiration_utc,
)
from mono365.teams.tap_cleanup_runner import run_due_tap_message_cleanups
from mono365.teams.tap_cleanup_schedule import schedule_tap_message_cleanup
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_sharing import TeamsTapShareSendResult

TENANT = "11111111-1111-4111-8111-111111111111"
OTHER_TENANT = "22222222-2222-4222-8222-222222222222"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OTHER_OPERATOR = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
CHAT_ID = "19:peer@thread.v2"
MESSAGE_ID = "1700000000000"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
SYNTH_SECRET = "SYNTH-CLEANUP-SECRET-99"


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
        self.calls: list[tuple[str, str]] = []

    def get(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("GET", url))
        return self._responses.pop(0)

    def post(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("POST", url))
        if not self._responses:
            raise AssertionError(f"Unexpected POST {url}")
        return self._responses.pop(0)


class _TokenAuth:
    def acquire_access_token(self, capabilities):  # noqa: ANN001
        return "synthetic-token"


def _session(*, tenant: str = TENANT, operator: str = OPERATOR) -> GraphSession:
    return GraphSession(
        tenant,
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
            object_id=operator,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _destination() -> TeamsDestination:
    return TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id=CHAT_ID,
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        label="Verified coworker one-to-one chat",
        verification_summary="Synthetic verified destination",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="peer@contoso.com",
    )


def _tap(*, expires_at: datetime) -> EphemeralCredential:
    return EphemeralCredential(
        operation_id="op-1",
        target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        target_upn="peer@contoso.com",
        target_display_name="Peer",
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=SYNTH_SECRET,
        expires_at=expires_at,
        starts_at=NOW - timedelta(hours=1),
        is_usable_once=True,
    )


def _send_result(*, message_id: str | None = MESSAGE_ID, status: int = 201) -> TeamsTapShareSendResult:
    return TeamsTapShareSendResult(
        destination=_destination(),
        graph_result=TeamsGraphMessageResult(
            http_status=status,
            message_id=message_id,
            request_id="req-send",
        ),
        delivery_note="accepted",
        tap_count=1,
    )


def _record(
    *,
    status: TapCleanupStatus = TapCleanupStatus.DUE,
    due: datetime | None = None,
    tenant: str = TENANT,
    sender: str = OPERATOR,
) -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=tenant,
        sender_object_id=sender,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
        cleanup_due_at=due or (NOW - timedelta(minutes=5)),
        status=status,
    )


def _store_path(tmp_path: Path) -> TapMessageCleanupStore:
    return TapMessageCleanupStore(tmp_path / "cleanup.json")


def test_latest_tap_expiration_uses_latest_timestamp() -> None:
    early = NOW + timedelta(hours=1)
    late = NOW + timedelta(hours=3)
    latest = latest_tap_expiration_utc((_tap(expires_at=early), _tap(expires_at=late)))
    assert latest == late


def test_schedule_requires_confirmed_message_id(tmp_path: Path) -> None:
    store = _store_path(tmp_path)
    ambiguous = _send_result(message_id=None)
    outcome = schedule_tap_message_cleanup(
        store=store,
        session=_session(),
        destination=_destination(),
        send_result=ambiguous,
        credentials=(_tap(expires_at=NOW + timedelta(hours=2)),),
    )
    assert not outcome.promised
    assert store.load_records() == ()


def test_schedule_persists_non_secret_fields_only(tmp_path: Path) -> None:
    store = _store_path(tmp_path)
    expires = NOW + timedelta(hours=2)
    outcome = schedule_tap_message_cleanup(
        store=store,
        session=_session(),
        destination=_destination(),
        send_result=_send_result(),
        credentials=(_tap(expires_at=expires),),
        now=NOW,
    )
    assert outcome.promised
    records = store.load_records()
    assert len(records) == 1
    record = records[0]
    assert record.cleanup_due_at == expires
    assert record.status is TapCleanupStatus.SCHEDULED
    raw = store.path.read_text(encoding="utf-8")
    assert SYNTH_SECRET not in raw
    assert "secret" not in raw.casefold()


def test_schedule_marks_due_when_expiration_passed(tmp_path: Path) -> None:
    store = _store_path(tmp_path)
    expires = NOW - timedelta(minutes=1)
    outcome = schedule_tap_message_cleanup(
        store=store,
        session=_session(),
        destination=_destination(),
        send_result=_send_result(),
        credentials=(_tap(expires_at=expires),),
        now=NOW,
    )
    assert outcome.record is not None
    assert outcome.record.status is TapCleanupStatus.DUE


def test_reconcile_moves_overdue_scheduled_to_due(tmp_path: Path) -> None:
    store = _store_path(tmp_path)
    future = NOW + timedelta(hours=1)
    store.save_records(
        (
            _record(status=TapCleanupStatus.SCHEDULED, due=future),
            _record(status=TapCleanupStatus.SCHEDULED, due=NOW - timedelta(minutes=1)),
        )
    )
    reconcile_cleanup_records(store, now=NOW)
    statuses = {item.status for item in store.load_records()}
    assert TapCleanupStatus.DUE in statuses
    assert TapCleanupStatus.SCHEDULED in statuses


def _graph_client(http: _FakeHttp) -> TeamsGraphClient:
    return TeamsGraphClient(_TokenAuth(), http=http)


def _patch_client(monkeypatch, client: TeamsGraphClient) -> None:
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: client,
    )


def test_attempt_cleanup_204_via_client(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record()
    store.save_records((record,))
    http = _FakeHttp([_FakeResponse(204)])
    _patch_client(monkeypatch, _graph_client(http))
    updated = attempt_tap_message_cleanup(
        store=store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.COMPLETED
    assert any("softDelete" in url for _method, url in http.calls)


def test_attempt_cleanup_403_pending_authorization(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record()
    store.save_records((record,))

    class _Client:
        def soft_delete_chat_message(self, **kwargs):  # noqa: ANN003
            raise GraphPermissionError(
                GraphErrorDetails(
                    status=403,
                    code="Forbidden",
                    message="Forbidden",
                    retries=0,
                )
            )

    monkeypatch.setattr("mono365.teams.tap_cleanup.TeamsGraphClient", lambda _auth: _Client())
    updated = attempt_tap_message_cleanup(
        store=store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.PENDING_AUTHORIZATION
    assert updated.last_error_category is TapCleanupErrorCategory.AUTHORIZATION


def test_attempt_cleanup_404_uncertain(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record()
    store.save_records((record,))
    http = _FakeHttp(
        [
            _FakeResponse(
                404,
                {"error": {"code": "NotFound", "message": "Not found"}},
            )
        ]
    )
    _patch_client(monkeypatch, _graph_client(http))
    updated = attempt_tap_message_cleanup(
        store=store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.UNCERTAIN
    assert updated.last_error_category is TapCleanupErrorCategory.NOT_FOUND


def test_attempt_cleanup_429_retries_then_completes(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record()
    store.save_records((record,))
    http = _FakeHttp(
        [
            _FakeResponse(
                429,
                {"error": {"code": "TooManyRequests", "message": "Slow down"}},
                headers={"Retry-After": "0"},
            ),
            _FakeResponse(204),
        ]
    )
    _patch_client(monkeypatch, _graph_client(http))
    sleeps: list[float] = []
    updated = attempt_tap_message_cleanup(
        store=store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
        sleep=sleeps.append,
    )
    assert updated.status is TapCleanupStatus.COMPLETED
    assert len(http.calls) == 2


def test_attempt_cleanup_network_uncertain(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record()
    store.save_records((record,))

    class _Client:
        def soft_delete_chat_message(self, **kwargs):  # noqa: ANN003
            raise GraphNetworkError(
                GraphErrorDetails(
                    status=None,
                    code="network_error",
                    message="timeout",
                    retries=0,
                )
            )

    monkeypatch.setattr("mono365.teams.tap_cleanup.TeamsGraphClient", lambda _auth: _Client())
    updated = attempt_tap_message_cleanup(
        store=store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.UNCERTAIN
    assert updated.last_error_category is TapCleanupErrorCategory.NETWORK


def test_identity_mismatch_marks_failed_without_graph_call(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record(tenant=OTHER_TENANT)
    store.save_records((record,))
    called = False

    def fail_if_called(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal called
        called = True

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: type("C", (), {"soft_delete_chat_message": fail_if_called})(),
    )
    updated = attempt_tap_message_cleanup(
        store=store,
        session=_session(),
        auth=_TokenAuth(),
        record=record,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.FAILED
    assert updated.last_error_category is TapCleanupErrorCategory.IDENTITY_MISMATCH
    assert not called


def test_runner_skips_records_for_other_operator(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    store.save_records((_record(sender=OTHER_OPERATOR),))
    called = False

    def fail_attempt(**kwargs):  # noqa: ANN003
        nonlocal called
        called = True
        raise AssertionError("should not run")

    monkeypatch.setattr("mono365.teams.tap_cleanup_runner.attempt_tap_message_cleanup", fail_attempt)
    processed = run_due_tap_message_cleanups(
        session=_session(),
        auth=_TokenAuth(),
        store=store,
        now=NOW,
    )
    assert processed == 0
    assert not called


def test_cleanup_retry_eligible_statuses() -> None:
    assert cleanup_retry_eligible(_record(status=TapCleanupStatus.DUE))
    assert cleanup_retry_eligible(_record(status=TapCleanupStatus.UNCERTAIN))
    assert not cleanup_retry_eligible(_record(status=TapCleanupStatus.COMPLETED))
    assert not cleanup_retry_eligible(_record(status=TapCleanupStatus.SCHEDULED))


def test_record_matches_session_requires_operator() -> None:
    session = _session()
    assert record_matches_session(_record(), session)
    assert not record_matches_session(_record(tenant=OTHER_TENANT), session)


def test_soft_delete_client_posts_expected_url() -> None:
    http = _FakeHttp([_FakeResponse(204)])
    client = TeamsGraphClient(_TokenAuth(), http=http)
    client.soft_delete_chat_message(
        sender_user_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
    )
    assert len(http.calls) == 1
    _method, url = http.calls[0]
    assert url.endswith("/softDelete")
    assert "peer%40thread" in url or "peer@thread" in url


def test_runner_processes_due_record(tmp_path: Path, monkeypatch) -> None:
    store = _store_path(tmp_path)
    record = _record()
    store.save_records((record,))

    attempts: list[str] = []

    def track(**kwargs):  # noqa: ANN003
        attempts.append(kwargs["record"].record_id)
        return TapMessageCleanupRecord(
            record_id=record.record_id,
            tenant_id=record.tenant_id,
            sender_object_id=record.sender_object_id,
            chat_id=record.chat_id,
            message_id=record.message_id,
            cleanup_due_at=record.cleanup_due_at,
            status=TapCleanupStatus.COMPLETED,
            attempt_count=1,
            last_error_category=TapCleanupErrorCategory.NONE,
        )

    monkeypatch.setattr("mono365.teams.tap_cleanup_runner.attempt_tap_message_cleanup", track)
    count = run_due_tap_message_cleanups(
        session=_session(),
        auth=_TokenAuth(),
        store=store,
        now=NOW,
    )
    assert count == 1
    assert attempts == [record.record_id]


def test_store_rejects_invalid_message_id_on_load(tmp_path: Path) -> None:
    store = _store_path(tmp_path)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        json.dumps(
            {
                "version": 1,
                "records": [
                    {
                        "record_id": str(uuid4()),
                        "tenant_id": TENANT,
                        "sender_object_id": OPERATOR,
                        "chat_id": CHAT_ID,
                        "message_id": "../../evil",
                        "cleanup_due_at": NOW.isoformat(),
                        "status": "due",
                        "attempt_count": 0,
                        "last_error_category": "none",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="message_id"):
        store.load_records()
