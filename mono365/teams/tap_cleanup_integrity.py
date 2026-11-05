"""HMAC integrity for locally persisted TAP cleanup records."""

from __future__ import annotations

import hashlib
import hmac
import os
import sys
from datetime import timezone
from pathlib import Path

from mono365.core.paths import get_app_paths
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_slots import canonical_tap_slots_digest

_KEY_BYTES = 32


def cleanup_signing_key_path() -> Path:
    return get_app_paths().teams_tap_cleanup_signing_key


def load_or_create_cleanup_signing_key(path: Path | None = None) -> bytes:
    target = path or cleanup_signing_key_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raw = target.read_bytes()
        if len(raw) >= _KEY_BYTES:
            return raw[:_KEY_BYTES]
    key = os.urandom(_KEY_BYTES)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, key)
    finally:
        os.close(fd)
    _restrict_key_permissions(target)
    return key


def _legacy_canonical_string(record: TapMessageCleanupRecord) -> str:
    """Byte-compatible with pre-tap_slots HMAC (ten fields, no trailing delimiter)."""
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


def _claim_canonical_suffix(record: TapMessageCleanupRecord) -> str:
    token = (record.active_claim_token or "").casefold()
    started = (
        record.claim_started_at.astimezone(timezone.utc).isoformat()
        if record.claim_started_at is not None
        else ""
    )
    return "|".join((token, started))


def _claim_metadata_complete(record: TapMessageCleanupRecord) -> bool:
    has_token = bool((record.active_claim_token or "").strip())
    has_started = record.claim_started_at is not None
    return has_token and has_started


def _claim_metadata_absent(record: TapMessageCleanupRecord) -> bool:
    has_token = bool((record.active_claim_token or "").strip())
    has_started = record.claim_started_at is not None
    return not has_token and not has_started


def claim_metadata_is_valid(record: TapMessageCleanupRecord) -> bool:
    """Claim fields must be absent together or present together; IN_PROGRESS requires both."""
    if _claim_metadata_absent(record):
        if record.status is TapCleanupStatus.IN_PROGRESS:
            return False
        return True
    if not _claim_metadata_complete(record):
        return False
    return True


def _integrity_canonical_variants(record: TapMessageCleanupRecord) -> tuple[str, ...]:
    if not claim_metadata_is_valid(record):
        return ()
    base = _legacy_canonical_string(record)
    slots = canonical_tap_slots_digest(record.tap_slots)
    if _claim_metadata_complete(record):
        claim = _claim_canonical_suffix(record)
        if slots:
            return ("|".join((base, slots, claim)),)
        return ("|".join((base, claim)),)
    if slots:
        return ("|".join((base, slots)),)
    return (base, "|".join((base, "")))


def legacy_record_integrity_digest(
    record: TapMessageCleanupRecord,
    *,
    key: bytes,
) -> str:
    digest = hmac.new(
        key,
        _legacy_canonical_string(record).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest


def record_integrity_digest_with_tap_slots(
    record: TapMessageCleanupRecord,
    *,
    key: bytes,
) -> str:
    canonical = "|".join(
        (
            _legacy_canonical_string(record),
            canonical_tap_slots_digest(record.tap_slots),
        )
    )
    digest = hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest


def record_integrity_digest(
    record: TapMessageCleanupRecord,
    *,
    key: bytes,
) -> str:
    if (
        not record.tap_slots
        and record.active_claim_token is None
        and record.claim_started_at is None
    ):
        return legacy_record_integrity_digest(record, key=key)
    variants = _integrity_canonical_variants(record)
    if not variants:
        raise ValueError("Cleanup record claim metadata is incomplete or inconsistent.")
    canonical = variants[-1]
    digest = hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest


def verify_record_integrity(
    record: TapMessageCleanupRecord,
    *,
    integrity: str,
    key: bytes,
) -> bool:
    if not isinstance(integrity, str) or not integrity.strip():
        return False
    if not claim_metadata_is_valid(record):
        return False
    normalized = integrity.strip().casefold()
    for canonical in _integrity_canonical_variants(record):
        expected = hmac.new(
            key,
            canonical.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(expected, normalized):
            return True
    return False


def _restrict_key_permissions(path: Path) -> None:
    if sys.platform == "win32":
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        return
