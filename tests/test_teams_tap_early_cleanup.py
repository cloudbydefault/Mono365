"""Early Teams TAP message cleanup after operator revoke."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from mono365.actions.tap_early_teams_cleanup import (
    build_early_cleanup_review,
    execute_early_cleanup,
)
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
)
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup
from mono365.teams.tap_cleanup_early import (
    evaluate_early_cleanup_review,
    find_associated_cleanup_records,
)
from mono365.teams.tap_cleanup_integrity import record_integrity_digest
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot, tap_slots_from_credentials
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind

TENANT = "11111111-1111-4111-8111-111111111111"
OTHER_TENANT = "22222222-2222-4222-8222-222222222222"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OTHER_OPERATOR = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
USER_A = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
USER_B = "99999999-9999-4999-8999-999999999999"
METHOD_A = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
METHOD_B = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
CHAT_ID = "19:peer@thread.v2"
MESSAGE_ID = "1700000000000"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
CREATED = NOW - timedelta(hours=2)


@pytest.fixture
def signed_store(tmp_path, monkeypatch):
    key_path = tmp_path / "signing.key"
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_integrity.cleanup_signing_key_path",
        lambda: key_path,
    )
    return TapMessageCleanupStore(tmp_path / "cleanup.json")


def _not_found() -> GraphNotFoundError:
    return GraphNotFoundError(GraphErrorDetails(404, "NotFound", "missing"))


def _permission_denied() -> GraphPermissionError:
    return GraphPermissionError(GraphErrorDetails(403, "Forbidden", "denied"))


def _network_offline() -> GraphNetworkError:
    return GraphNetworkError(GraphErrorDetails(None, "Network", "offline"))


@pytest.fixture
def graph_client() -> object:
    return object()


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
                GraphCapability.USER_TAP_READWRITE,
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


def _slot(
    *,
    user: str = USER_A,
    method: str | None = METHOD_A,
    created: datetime | None = CREATED,
) -> TapCleanupTapSlot:
    return TapCleanupTapSlot(
        user_object_id=user,
        authentication_method_id=method,
        method_created_at=created,
    )


def _record(
    *,
    slots: tuple[TapCleanupTapSlot, ...] = (),
    status: TapCleanupStatus = TapCleanupStatus.SCHEDULED,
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
        cleanup_due_at=due or (NOW + timedelta(hours=4)),
        status=status,
        tap_slots=slots,
    )


def _tap_method(
    *,
    method_id: str = METHOD_A,
    is_usable: bool | None = True,
    created: datetime | None = CREATED,
    starts: datetime | None = CREATED,
    lifetime_minutes: int = 480,
) -> TapAuthenticationMethod:
    return TapAuthenticationMethod(
        method_id=method_id,
        created_at=created,
        starts_at=starts,
        lifetime_minutes=lifetime_minutes,
        is_usable_once=True,
        is_usable=is_usable,
    )


class _TokenAuth:
    def acquire_access_token(self, capabilities):  # noqa: ANN001
        return "synthetic-token"


def test_tap_slots_from_credentials_omits_secrets() -> None:
    cred = EphemeralCredential(
        operation_id="op-1",
        target_object_id=USER_A,
        target_upn="a@contoso.com",
        target_display_name="A",
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value="SECRET-NOT-STORED",
        expires_at=NOW + timedelta(hours=1),
        authentication_method_id=METHOD_A,
        method_created_at=CREATED,
    )
    slots = tap_slots_from_credentials((cred,))
    assert len(slots) == 1
    assert slots[0].authentication_method_id == METHOD_A
    mapping = slots[0].to_mapping()
    assert "secret" not in mapping


def test_legacy_record_blocks_early_cleanup(graph_client) -> None:
    record = _record(slots=())
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "tap identity" in (review.detail or "").casefold()


def test_single_revoked_tap_eligible(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is True
    assert review.tap_count == 1


def test_two_taps_one_active_blocks(graph_client, monkeypatch) -> None:
    record = _record(
        slots=(
            _slot(user=USER_A, method=METHOD_A),
            _slot(user=USER_B, method=METHOD_B),
        )
    )

    def fake_get(_client, user_id: str, method_id: str) -> TapAuthenticationMethod:
        if user_id == USER_A and method_id == METHOD_A:
            return _tap_method(method_id=METHOD_A, is_usable=False)
        return _tap_method(method_id=METHOD_B, is_usable=True)

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "blocked" in review.summary.casefold()


def test_two_taps_both_revoked_eligible(graph_client, monkeypatch) -> None:
    record = _record(
        slots=(
            _slot(user=USER_A, method=METHOD_A),
            _slot(user=USER_B, method=METHOD_B),
        )
    )
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is True


def test_expired_tap_eligible(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    expired_start = NOW - timedelta(hours=10)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(
            is_usable=True,
            created=expired_start,
            starts=expired_start,
            lifetime_minutes=30,
        ),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is True


def test_missing_method_with_replacement_blocks(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))

    def fake_get(_client, _user, _method):
        raise _not_found()

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.read_user_tap_method_state",
        lambda _c, _u: (_tap_method(method_id="ffffffff-ffff-4fff-8fff-ffffffffffff"), None),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "different temporary access pass" in (review.detail or "").casefold()


def test_missing_method_without_replacement_eligible(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))

    def fake_get(_client, _user, _method):
        raise _not_found()

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.read_user_tap_method_state",
        lambda _c, _u: (None, None),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is True


def test_permission_error_blocks(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))

    def fake_get(_client, _user, _method):
        raise _permission_denied()

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "uncertain" in review.summary.casefold()


def test_network_error_blocks(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))

    def fake_get(_client, _user, _method):
        raise _network_offline()

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False


def test_completed_record_not_eligible(graph_client) -> None:
    record = _record(slots=(_slot(),), status=TapCleanupStatus.COMPLETED)
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False


def test_find_associated_records_by_slot(signed_store) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    matches = find_associated_cleanup_records(
        signed_store,
        user_object_id=USER_A,
        authentication_method_id=METHOD_A,
    )
    assert len(matches) == 1
    assert matches[0].record_id == record.record_id


def test_legacy_record_not_associated(signed_store) -> None:
    signed_store.upsert(_record(slots=()))
    matches = find_associated_cleanup_records(
        signed_store,
        user_object_id=USER_A,
        authentication_method_id=METHOD_A,
    )
    assert matches == ()


def test_integrity_round_trip_with_slots(signed_store) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    loaded = signed_store.load_records()
    assert len(loaded) == 1
    assert loaded[0].tap_slots == record.tap_slots


def test_integrity_includes_tap_slots(signed_store) -> None:
    record = _record(slots=(_slot(),))
    key = signed_store._signing_key()  # noqa: SLF001
    digest_with = record_integrity_digest(record, key=key, include_tap_slots=True)
    digest_without = record_integrity_digest(record, key=key, include_tap_slots=False)
    assert digest_with != digest_without


def test_execute_early_wrong_tenant_does_not_delete(
    signed_store,
    graph_client,
    monkeypatch,
) -> None:
    record = _record(slots=(_slot(),), tenant=OTHER_TENANT)
    signed_store.upsert(record)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    review = build_early_cleanup_review(
        signed_store,
        graph_client,
        user_object_id=USER_A,
        authentication_method_id=METHOD_A,
    )
    assert review is not None and review.eligible
    result = execute_early_cleanup(
        store=signed_store,
        session=_session(),
        auth=_TokenAuth(),
        read_client=graph_client,
        record=review.record,
    )
    assert result.record.status is TapCleanupStatus.FAILED
    assert result.record.last_error_category.value == "identity_mismatch"


def test_allow_before_due_at_enables_early_soft_delete(
    signed_store,
    monkeypatch,
) -> None:
    from mono365.teams.messaging import TeamsGraphMessageResult

    record = _record(slots=(_slot(),), due=NOW + timedelta(hours=5))
    signed_store.upsert(record)
    session = _session()

    class _FakeTeams:
        def soft_delete_chat_message(self, **_kwargs):
            return TeamsGraphMessageResult(
                http_status=204,
                message_id=MESSAGE_ID,
                request_id="r",
            )

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: _FakeTeams(),
    )
    updated = attempt_tap_message_cleanup(
        store=signed_store,
        session=session,
        auth=_TokenAuth(),
        record=record,
        allow_before_due_at=True,
        now=NOW,
    )
    assert updated.status is TapCleanupStatus.COMPLETED


def test_stale_early_token_ignored_by_controller(signed_store) -> None:
    from mono365.ui.tap_revoke_state import TapEarlyCleanupReviewPayload, TapRevokeController

    class _Service:
        generation = 1

        def graph_client(self):
            return object()

        @property
        def session(self):
            return _session()

        _auth = _TokenAuth()

    controller = TapRevokeController(_Service(), cleanup_store=signed_store)
    received: list[object] = []
    controller.early_review_completed.connect(received.append)
    controller._early_token = 2  # noqa: SLF001
    payload = TapEarlyCleanupReviewPayload(
        review=None,
        user_object_id=USER_A,
        authentication_method_id=METHOD_A,
        early_token=1,
    )
    controller._early_review_done(None, payload, 1)  # type: ignore[arg-type]
    assert received == []
