"""HMAC integrity for locally persisted TAP cleanup records."""

from __future__ import annotations

import hmac
import hashlib
import os
import sys
from datetime import timezone
from pathlib import Path

from mono365.core.paths import get_app_paths
from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord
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


def record_integrity_digest(
    record: TapMessageCleanupRecord,
    *,
    key: bytes,
    include_tap_slots: bool = True,
) -> str:
    canonical = "|".join(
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
            (
                canonical_tap_slots_digest(record.tap_slots)
                if include_tap_slots
                else ""
            ),
        )
    )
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
    expected = record_integrity_digest(record, key=key, include_tap_slots=True)
    if hmac.compare_digest(expected, integrity.strip().casefold()):
        return True
    if record.tap_slots:
        return False
    legacy = record_integrity_digest(record, key=key, include_tap_slots=False)
    return hmac.compare_digest(legacy, integrity.strip().casefold())


def _restrict_key_permissions(path: Path) -> None:
    if sys.platform == "win32":
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        return
