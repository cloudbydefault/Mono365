"""HMAC integrity for in-flight claim metadata on TAP cleanup records."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from mono365.teams.tap_cleanup_integrity import (
    legacy_record_integrity_digest,
    record_integrity_digest,
    record_integrity_digest_with_tap_slots,
    verify_record_integrity,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
METHOD = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
CHAT_ID = "19:peer@thread.v2"
MESSAGE_ID = "1700000000000"
RECORD_ID = "33333333-3333-4333-8333-333333333333"
CLAIM_TOKEN = "55555555-5555-4555-8555-555555555555"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
CREATED = NOW - timedelta(hours=1)
KEY = b"\x02" * 32


def _legacy_record() -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=RECORD_ID,
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.SCHEDULED,
    )


def _slotted_record() -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=str(UUID("44444444-4444-4444-8444-444444444444")),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id="1700000000001",
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.SCHEDULED,
        tap_slots=(
            TapCleanupTapSlot(
                user_object_id=USER,
                authentication_method_id=METHOD,
                method_created_at=CREATED,
            ),
        ),
    )


def _in_progress_record(*, slotted: bool = False) -> TapMessageCleanupRecord:
    base = _slotted_record() if slotted else _legacy_record()
    return TapMessageCleanupRecord(
        record_id=base.record_id,
        tenant_id=base.tenant_id,
        sender_object_id=base.sender_object_id,
        chat_id=base.chat_id,
        message_id=base.message_id,
        cleanup_due_at=base.cleanup_due_at,
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=1,
        tap_slots=base.tap_slots,
        active_claim_token=CLAIM_TOKEN,
        claim_started_at=NOW,
    )


@pytest.fixture
def signed_store(tmp_path, monkeypatch):
    key_path = tmp_path / "tap_cleanup_signing.key"
    key_path.write_bytes(KEY)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_integrity.cleanup_signing_key_path",
        lambda: key_path,
    )
    return TapMessageCleanupStore(tmp_path / "cleanup.json")


def test_legacy_without_claim_metadata_accepted() -> None:
    record = _legacy_record()
    integrity = legacy_record_integrity_digest(record, key=KEY)
    assert verify_record_integrity(record, integrity=integrity, key=KEY)


def test_slotted_without_claim_metadata_accepted() -> None:
    record = _slotted_record()
    integrity = record_integrity_digest(record, key=KEY)
    assert verify_record_integrity(record, integrity=integrity, key=KEY)
    legacy_only = legacy_record_integrity_digest(record, key=KEY)
    assert not verify_record_integrity(record, integrity=legacy_only, key=KEY)


def test_in_progress_with_signed_claim_metadata_accepted() -> None:
    for slotted in (False, True):
        record = _in_progress_record(slotted=slotted)
        integrity = record_integrity_digest(record, key=KEY)
        assert verify_record_integrity(record, integrity=integrity, key=KEY)


def test_add_claim_token_without_recomputing_hmac_rejected() -> None:
    record = _slotted_record()
    integrity = record_integrity_digest(record, key=KEY)
    tampered = _in_progress_record(slotted=True)
    assert tampered.record_id == record.record_id
    assert not verify_record_integrity(tampered, integrity=integrity, key=KEY)

    legacy = _legacy_record()
    legacy_integrity = legacy_record_integrity_digest(legacy, key=KEY)
    tampered_legacy = TapMessageCleanupRecord(
        record_id=legacy.record_id,
        tenant_id=legacy.tenant_id,
        sender_object_id=legacy.sender_object_id,
        chat_id=legacy.chat_id,
        message_id=legacy.message_id,
        cleanup_due_at=legacy.cleanup_due_at,
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=1,
        active_claim_token=CLAIM_TOKEN,
        claim_started_at=NOW,
    )
    assert not verify_record_integrity(
        tampered_legacy,
        integrity=legacy_integrity,
        key=KEY,
    )


def test_modify_claim_timestamp_without_hmac_rejected() -> None:
    record = _in_progress_record(slotted=True)
    integrity = record_integrity_digest(record, key=KEY)
    shifted = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=record.status,
        attempt_count=record.attempt_count,
        tap_slots=record.tap_slots,
        active_claim_token=record.active_claim_token,
        claim_started_at=NOW + timedelta(minutes=5),
    )
    assert not verify_record_integrity(shifted, integrity=integrity, key=KEY)


def test_partial_claim_fields_rejected() -> None:
    record = _in_progress_record()
    integrity = record_integrity_digest(record, key=KEY)
    token_only = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=record.status,
        attempt_count=record.attempt_count,
        active_claim_token=record.active_claim_token,
        claim_started_at=None,
    )
    assert not verify_record_integrity(token_only, integrity=integrity, key=KEY)

    started_only = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=record.status,
        attempt_count=record.attempt_count,
        active_claim_token=None,
        claim_started_at=record.claim_started_at,
    )
    assert not verify_record_integrity(started_only, integrity=integrity, key=KEY)


def test_slotted_in_progress_rejects_slots_only_hmac() -> None:
    record = _in_progress_record(slotted=True)
    slots_only = record_integrity_digest_with_tap_slots(
        TapMessageCleanupRecord(
            record_id=record.record_id,
            tenant_id=record.tenant_id,
            sender_object_id=record.sender_object_id,
            chat_id=record.chat_id,
            message_id=record.message_id,
            cleanup_due_at=record.cleanup_due_at,
            status=TapCleanupStatus.SCHEDULED,
            tap_slots=record.tap_slots,
        ),
        key=KEY,
    )
    assert not verify_record_integrity(record, integrity=slots_only, key=KEY)


def test_in_progress_without_claim_metadata_rejected() -> None:
    record = TapMessageCleanupRecord(
        record_id=RECORD_ID,
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=1,
    )
    integrity = legacy_record_integrity_digest(
        TapMessageCleanupRecord(
            record_id=RECORD_ID,
            tenant_id=TENANT,
            sender_object_id=OPERATOR,
            chat_id=CHAT_ID,
            message_id=MESSAGE_ID,
            cleanup_due_at=NOW + timedelta(hours=2),
            status=TapCleanupStatus.DUE,
            attempt_count=1,
        ),
        key=KEY,
    )
    assert not verify_record_integrity(record, integrity=integrity, key=KEY)


def test_previously_signed_legacy_record_loads_from_store(tmp_path, monkeypatch) -> None:
    record = _legacy_record()
    integrity = legacy_record_integrity_digest(record, key=KEY)
    store_path = tmp_path / "cleanup.json"
    key_path = tmp_path / "tap_cleanup_signing.key"
    key_path.write_bytes(KEY)
    monkeypatch.setattr(
        "mono365.teams.tap_cleanup_integrity.cleanup_signing_key_path",
        lambda: key_path,
    )
    payload = {
        "version": 2,
        "records": [{**record.to_mapping(), "integrity": integrity}],
    }
    store_path.write_text(json.dumps(payload), encoding="utf-8")
    store = TapMessageCleanupStore(store_path)
    loaded = store.load_records()
    assert len(loaded) == 1
    assert loaded[0].status is TapCleanupStatus.SCHEDULED


def test_in_progress_round_trips_through_store(signed_store) -> None:
    record = _in_progress_record(slotted=True)
    signed_store.upsert(record)
    loaded = signed_store.get(record.record_id)
    assert loaded is not None
    assert loaded.status is TapCleanupStatus.IN_PROGRESS
    assert loaded.active_claim_token == CLAIM_TOKEN
