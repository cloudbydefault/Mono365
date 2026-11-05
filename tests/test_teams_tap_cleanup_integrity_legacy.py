"""Legacy TAP cleanup HMAC compatibility (pre-tap_slots main branch algorithm)."""

from __future__ import annotations

import hashlib
import hmac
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
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
CREATED = NOW - timedelta(hours=1)
KEY = b"\x01" * 32


def _main_branch_legacy_canonical_string(record: TapMessageCleanupRecord) -> str:
    """Independent copy of the main-branch signing input (ten fields only)."""
    return "|".join(
        (
            record.record_id.casefold(),
            record.tenant_id.casefold(),
            record.sender_object_id.casefold(),
            record.chat_id,
            record.message_id,
            record.cleanup_due_at.astimezone(timezone.utc).isoformat(),
            record.status.value,
            str(record.attempt_count),
            record.last_error_category.value,
            (
                record.retry_not_before.astimezone(timezone.utc).isoformat()
                if record.retry_not_before is not None
                else ""
            ),
        )
    )


def _main_branch_legacy_digest(record: TapMessageCleanupRecord, *, key: bytes) -> str:
    canonical = _main_branch_legacy_canonical_string(record)
    return hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def _legacy_record() -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=RECORD_ID,
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id=CHAT_ID,
        message_id=MESSAGE_ID,
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.SCHEDULED,
        tap_slots=(),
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


@pytest.fixture
def signed_store(tmp_path, monkeypatch):
    store_path = tmp_path / "cleanup.json"
    return TapMessageCleanupStore(store_path)


def test_legacy_digest_matches_main_branch_algorithm() -> None:
    record = _legacy_record()
    assert legacy_record_integrity_digest(record, key=KEY) == _main_branch_legacy_digest(
        record,
        key=KEY,
    )
    assert (
        record_integrity_digest(record, key=KEY)
        == _main_branch_legacy_digest(record, key=KEY)
    )


def test_legacy_signed_json_loads_from_store(tmp_path, monkeypatch) -> None:
    record = _legacy_record()
    integrity = _main_branch_legacy_digest(record, key=KEY)
    store_path = tmp_path / "cleanup.json"
    key_path = tmp_path / "tap_cleanup_signing.key"
    key_path.write_bytes(KEY)
    payload = {
        "version": 2,
        "records": [
            {
                **record.to_mapping(),
                "integrity": integrity,
            }
        ],
    }
    store_path.write_text(json.dumps(payload), encoding="utf-8")
    store = TapMessageCleanupStore(store_path)
    loaded = store.load_records()
    assert len(loaded) == 1
    assert loaded[0].record_id == RECORD_ID


def test_empty_slots_accepts_slots_variant_without_trailing_pipe_mismatch() -> None:
    record = _legacy_record()
    legacy = _main_branch_legacy_digest(record, key=KEY)
    slots_variant = record_integrity_digest_with_tap_slots(record, key=KEY)
    assert legacy != slots_variant
    assert verify_record_integrity(record, integrity=legacy, key=KEY)
    assert verify_record_integrity(record, integrity=slots_variant, key=KEY)


def test_tampered_legacy_record_rejected() -> None:
    record = _legacy_record()
    integrity = _main_branch_legacy_digest(record, key=KEY)
    tampered = TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id="tampered",
        cleanup_due_at=record.cleanup_due_at,
        status=record.status,
        tap_slots=(),
    )
    assert not verify_record_integrity(tampered, integrity=integrity, key=KEY)


def test_slotted_record_requires_slots_digest() -> None:
    record = _slotted_record()
    integrity = record_integrity_digest(record, key=KEY)
    assert verify_record_integrity(record, integrity=integrity, key=KEY)
    legacy_only = legacy_record_integrity_digest(record, key=KEY)
    assert not verify_record_integrity(record, integrity=legacy_only, key=KEY)


def test_new_save_uses_legacy_for_empty_slots(tmp_path) -> None:
    key_path = tmp_path / "tap_cleanup_signing.key"
    key_path.write_bytes(KEY)
    store = TapMessageCleanupStore(tmp_path / "cleanup.json")
    record = _legacy_record()
    store.upsert(record)
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    integrity = raw["records"][0]["integrity"]
    assert integrity == _main_branch_legacy_digest(record, key=KEY)
