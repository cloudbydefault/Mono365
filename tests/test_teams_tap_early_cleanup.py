"""Early Teams TAP message cleanup after operator revoke."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from mono365.actions.tap_early_teams_cleanup import (
    TapEarlyCleanupRecordBinding,
    binding_from_record,
    build_early_cleanup_review,
    build_early_cleanup_reviews,
    execute_early_cleanup,
    load_verified_record_for_execution,
    record_matches_binding,
    require_early_cleanup_session,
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
from mono365.teams.tap_cleanup_integrity import (
    legacy_record_integrity_digest,
    record_integrity_digest,
    record_integrity_digest_with_tap_slots,
)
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
CHAT_ID_B = "19:other@thread.v2"
MESSAGE_ID = "1700000000000"
MESSAGE_ID_B = "1800000000001"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
CREATED = NOW - timedelta(hours=2)


def _record_with_ids(
    *,
    message_id: str = MESSAGE_ID,
    chat_id: str = CHAT_ID,
    slots: tuple[TapCleanupTapSlot, ...] = (),
    status: TapCleanupStatus = TapCleanupStatus.SCHEDULED,
    due: datetime | None = None,
) -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=chat_id,
        message_id=message_id,
        cleanup_due_at=due or (NOW + timedelta(hours=4)),
        status=status,
        tap_slots=slots,
    )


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


def _run_early_execute(
    *,
    store: TapMessageCleanupStore,
    graph_client,
    binding,
    session: GraphSession | None = None,
    generation: int = 1,
    expected_generation: int | None = None,
):
    session = session or _session()
    expected = expected_generation if expected_generation is not None else generation
    state = {"session": session, "generation": generation}

    def resolve_live_session():
        return state["session"], state["generation"]

    def resolve_live_auth():
        return _TokenAuth()

    return execute_early_cleanup(
        store=store,
        read_client=graph_client,
        binding=binding,
        expected_session_generation=expected,
        resolve_live_session=resolve_live_session,
        resolve_live_auth=resolve_live_auth,
    ), state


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

    def fake_get(_client, _user, method_id: str) -> TapAuthenticationMethod:
        return _tap_method(method_id=method_id, is_usable=False)

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is True


def test_expired_tap_eligible(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    expired_start = NOW - timedelta(hours=10)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(
            is_usable=True,
            created=CREATED,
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
    digest_with = record_integrity_digest(record, key=key)
    digest_legacy = legacy_record_integrity_digest(record, key=key)
    digest_slots_only = record_integrity_digest_with_tap_slots(record, key=key)
    assert digest_with == digest_slots_only
    assert digest_with != digest_legacy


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
    result, _state = _run_early_execute(
        store=signed_store,
        graph_client=graph_client,
        binding=binding_from_record(review.record),
    )
    assert result.record.status is TapCleanupStatus.SCHEDULED
    assert "tenant" in (result.review.detail or "").casefold()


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
        reviews=(),
        user_object_id=USER_A,
        authentication_method_id=METHOD_A,
        early_token=1,
        session_generation=1,
    )
    controller._early_review_done(None, payload, 1)  # type: ignore[arg-type]
    assert received == []


def _patch_get404_list(monkeypatch, replacement: TapAuthenticationMethod | None, error: str | None = None) -> None:
    def fake_get(_client, _user, _method):
        raise _not_found()

    monkeypatch.setattr("mono365.teams.tap_cleanup_early.get_user_tap_method", fake_get)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.read_user_tap_method_state",
        lambda _c, _u: (replacement, error),
    )


def test_get404_list_same_id_active_is_uncertain(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    _patch_get404_list(
        monkeypatch,
        _tap_method(is_usable=True),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "uncertain" in review.summary.casefold()
    assert "inconsistent" in (review.detail or "").casefold()


def test_get404_list_same_id_revoked_is_eligible(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    _patch_get404_list(
        monkeypatch,
        _tap_method(is_usable=False),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is True


def test_list_transient_failure_blocks(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    _patch_get404_list(monkeypatch, None, "Network error while reading Temporary Access Pass metadata.")
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "uncertain" in review.summary.casefold()


def test_unusable_method_with_metadata_conflict_blocks(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(created=CREATED),))
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(
            is_usable=False,
            created=CREATED + timedelta(minutes=5),
        ),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False
    assert "metadata changed" in (review.detail or "").casefold()


def test_expired_method_with_metadata_conflict_blocks(graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(created=CREATED),))
    expired_start = NOW - timedelta(hours=10)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(
            is_usable=True,
            created=expired_start + timedelta(minutes=30),
            starts=expired_start,
            lifetime_minutes=30,
        ),
    )
    review = evaluate_early_cleanup_review(record, graph_client, now=NOW)
    assert review.eligible is False


def test_build_reviews_returns_every_associated_record(
    signed_store,
    graph_client,
    monkeypatch,
) -> None:
    first = _record_with_ids(message_id=MESSAGE_ID, slots=(_slot(),))
    second = _record_with_ids(message_id=MESSAGE_ID_B, chat_id=CHAT_ID_B, slots=(_slot(),))
    signed_store.upsert(first)
    signed_store.upsert(second)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    reviews = build_early_cleanup_reviews(
        signed_store,
        graph_client,
        user_object_id=USER_A,
        authentication_method_id=METHOD_A,
    )
    assert len(reviews) == 2
    message_ids = {review.record.message_id for review in reviews}
    assert message_ids == {MESSAGE_ID, MESSAGE_ID_B}


def test_execute_deletes_bound_message_not_first_match(
    signed_store,
    graph_client,
    monkeypatch,
) -> None:
    first = _record_with_ids(message_id=MESSAGE_ID, slots=(_slot(),))
    second = _record_with_ids(message_id=MESSAGE_ID_B, chat_id=CHAT_ID_B, slots=(_slot(),))
    signed_store.upsert(first)
    signed_store.upsert(second)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    deleted: list[str] = []

    class _FakeTeams:
        def soft_delete_chat_message(self, *, message_id: str, **_kwargs):
            deleted.append(message_id)
            from mono365.teams.messaging import TeamsGraphMessageResult

            return TeamsGraphMessageResult(
                http_status=204,
                message_id=message_id,
                request_id="r",
            )

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: _FakeTeams(),
    )
    binding = binding_from_record(second)
    _run_early_execute(
        store=signed_store,
        graph_client=graph_client,
        binding=binding,
    )
    assert deleted == [MESSAGE_ID_B]


def test_execute_rejects_tampered_binding(signed_store, graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    binding = TapEarlyCleanupRecordBinding(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id="tampered-message-id",
    )
    result, _state = _run_early_execute(
        store=signed_store,
        graph_client=graph_client,
        binding=binding,
    )
    assert result.review.eligible is False
    assert "changed since confirmation" in (result.review.detail or "").casefold()


def test_execute_rejects_stale_session_generation(signed_store, graph_client, monkeypatch) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    result, _state = _run_early_execute(
        store=signed_store,
        graph_client=graph_client,
        binding=binding_from_record(record),
        generation=2,
        expected_generation=1,
    )
    assert "session changed" in (result.review.detail or "").casefold()


def test_execute_rejects_record_mutation_between_checks(
    signed_store,
    graph_client,
    monkeypatch,
) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    binding = binding_from_record(record)
    original_eval = evaluate_early_cleanup_review

    def eval_then_mutate(*args, **kwargs):
        review = original_eval(*args, **kwargs)
        signed_store.upsert(
            TapMessageCleanupRecord(
                record_id=record.record_id,
                tenant_id=record.tenant_id,
                sender_object_id=record.sender_object_id,
                chat_id=record.chat_id,
                message_id=record.message_id,
                cleanup_due_at=record.cleanup_due_at,
                status=TapCleanupStatus.DUE,
                attempt_count=1,
                tap_slots=record.tap_slots,
            )
        )
        return review

    monkeypatch.setattr(
        "mono365.actions.tap_early_teams_cleanup.evaluate_early_cleanup_review",
        eval_then_mutate,
    )
    result, _state = _run_early_execute(
        store=signed_store,
        graph_client=graph_client,
        binding=binding,
    )
    assert "changed while eligibility" in (result.review.detail or "").casefold()


def test_execute_rejects_uncertain_record_status(signed_store, graph_client) -> None:
    record = _record(slots=(_slot(),), status=TapCleanupStatus.UNCERTAIN)
    signed_store.upsert(record)
    result, _state = _run_early_execute(
        store=signed_store,
        graph_client=graph_client,
        binding=binding_from_record(record),
    )
    assert "uncertain state" in (result.review.detail or "").casefold()


def test_execute_aborts_when_session_unavailable_before_delete(
    signed_store,
    graph_client,
    monkeypatch,
) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    deleted: list[str] = []

    class _FakeTeams:
        def soft_delete_chat_message(self, *, message_id: str, **_kwargs):
            deleted.append(message_id)

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: _FakeTeams(),
    )
    state = {"session": _session(), "generation": 1, "calls": 0}

    def resolve_live_session():
        state["calls"] += 1
        if state["calls"] >= 3:
            return None, state["generation"]
        return state["session"], state["generation"]

    def resolve_live_auth():
        return _TokenAuth()

    result = execute_early_cleanup(
        store=signed_store,
        read_client=graph_client,
        binding=binding_from_record(record),
        expected_session_generation=1,
        resolve_live_session=resolve_live_session,
        resolve_live_auth=resolve_live_auth,
    )
    assert deleted == []
    assert "no longer available" in (result.review.detail or "").casefold()


def test_execute_aborts_when_tenant_switches_after_final_eligibility(
    signed_store,
    graph_client,
    monkeypatch,
) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_early.get_user_tap_method",
        lambda _c, _u, _m: _tap_method(is_usable=False),
    )
    deleted: list[str] = []

    class _FakeTeams:
        def soft_delete_chat_message(self, *, message_id: str, **_kwargs):
            deleted.append(message_id)

    monkeypatch.setattr(
        "mono365.teams.tap_cleanup.TeamsGraphClient",
        lambda _auth: _FakeTeams(),
    )
    original_session = _session()
    switched = _session(tenant=OTHER_TENANT)
    state = {"session": original_session, "generation": 1, "calls": 0}

    def resolve_live_session():
        state["calls"] += 1
        if state["calls"] >= 3:
            return switched, state["generation"]
        return state["session"], state["generation"]

    def resolve_live_auth():
        return _TokenAuth()

    result = execute_early_cleanup(
        store=signed_store,
        read_client=graph_client,
        binding=binding_from_record(record),
        expected_session_generation=1,
        resolve_live_session=resolve_live_session,
        resolve_live_auth=resolve_live_auth,
    )
    assert deleted == []
    assert "tenant" in (result.review.detail or "").casefold()


def test_load_verified_record_requires_binding_match(signed_store) -> None:
    record = _record(slots=(_slot(),))
    signed_store.upsert(record)
    binding = binding_from_record(record)
    loaded = load_verified_record_for_execution(signed_store, binding)
    assert record_matches_binding(loaded, binding)
    bad = TapEarlyCleanupRecordBinding(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id="other",
    )
    with pytest.raises(ValueError, match="changed since confirmation"):
        load_verified_record_for_execution(signed_store, bad)


def test_require_early_cleanup_session_checks_capabilities() -> None:
    session = _session()
    stripped = GraphSession(
        session.tenant_id,
        session.account_name,
        session.username,
        session.home_account_id,
        frozenset({GraphCapability.SIGN_IN}),
        session.connected_at,
        session.operator,
        session.auth_provider,
    )
    assert require_early_cleanup_session(
        stripped,
        expected_generation=1,
        live_generation=1,
    ) is not None
