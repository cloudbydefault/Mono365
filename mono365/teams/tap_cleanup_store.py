"""Persistent store for non-secret Teams TAP cleanup records."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Callable, Iterator

from mono365.core.paths import get_app_paths
from mono365.teams.tap_cleanup_integrity import (
    load_or_create_cleanup_signing_key,
    record_integrity_digest,
    verify_record_integrity,
)
from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord

logger = logging.getLogger(__name__)

_STORE_VERSION = 2


class TapMessageCleanupStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    @property
    def signing_key_path(self) -> Path:
        return self._path.parent / "tap_cleanup_signing.key"

    def _signing_key(self) -> bytes:
        return load_or_create_cleanup_signing_key(self.signing_key_path)

    def load_records(self) -> tuple[TapMessageCleanupRecord, ...]:
        with _store_lock(self._path):
            return self._load_records_unlocked()

    def save_records(self, records: tuple[TapMessageCleanupRecord, ...]) -> None:
        with _store_lock(self._path):
            self._save_records_unlocked(records)

    def upsert(self, record: TapMessageCleanupRecord) -> None:
        with _store_lock(self._path):
            records = list(self._load_records_unlocked())
            replaced = False
            for index, existing in enumerate(records):
                if existing.record_id == record.record_id:
                    records[index] = record
                    replaced = True
                    break
            if not replaced:
                records.append(record)
            self._save_records_unlocked(tuple(records))

    def get(self, record_id: str) -> TapMessageCleanupRecord | None:
        target = record_id.strip().casefold()
        for record in self.load_records():
            if record.record_id.casefold() == target:
                return record
        return None

    def replace_all(
        self,
        mutator: Callable[
            [tuple[TapMessageCleanupRecord, ...]],
            tuple[TapMessageCleanupRecord, ...],
        ],
    ) -> None:
        with _store_lock(self._path):
            self._save_records_unlocked(mutator(self._load_records_unlocked()))

    def _load_records_unlocked(self) -> tuple[TapMessageCleanupRecord, ...]:
        if not self._path.exists():
            return ()
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read cleanup records from {self._path}") from error
        if not isinstance(payload, dict):
            raise RuntimeError("Cleanup store must be a JSON object.")
        version = payload.get("version")
        if version not in (_STORE_VERSION, 1):
            raise RuntimeError("Unsupported cleanup store version.")
        raw_records = payload.get("records")
        if not isinstance(raw_records, list):
            return ()
        key = self._signing_key()
        records: list[TapMessageCleanupRecord] = []
        for item in raw_records:
            if not isinstance(item, dict):
                logger.warning("Skipping non-object cleanup record entry")
                continue
            try:
                records.append(_parse_verified_record(item, key=key, version=version))
            except ValueError as error:
                record_id = item.get("record_id")
                suffix = (
                    f" (record_id={record_id})"
                    if isinstance(record_id, str) and record_id.strip()
                    else ""
                )
                logger.warning(
                    "Skipping untrusted TAP cleanup record%s: %s",
                    suffix,
                    error,
                )
                continue
        return tuple(records)

    def _save_records_unlocked(
        self,
        records: tuple[TapMessageCleanupRecord, ...],
    ) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        key = self._signing_key()
        serialized = []
        for record in records:
            mapping = record.to_mapping()
            mapping["integrity"] = record_integrity_digest(record, key=key)
            serialized.append(mapping)
        payload = {
            "version": _STORE_VERSION,
            "records": serialized,
        }
        directory = self._path.parent
        fd, temporary_path_str = tempfile.mkstemp(
            dir=directory,
            prefix=f"{self._path.name}.",
            suffix=".tmp",
        )
        temporary_path = Path(temporary_path_str)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
            os.replace(temporary_path, self._path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink(missing_ok=True)
        _restrict_permissions(self._path)


def default_tap_cleanup_store() -> TapMessageCleanupStore:
    return TapMessageCleanupStore(get_app_paths().teams_tap_cleanup_file)


def _parse_verified_record(
    item: dict[str, object],
    *,
    key: bytes,
    version: int,
) -> TapMessageCleanupRecord:
    integrity = item.get("integrity")
    record = TapMessageCleanupRecord.from_mapping(item)
    if version == 1:
        raise ValueError(
            "legacy store version 1 records are not trusted; re-schedule cleanup in Mono365"
        )
    if not verify_record_integrity(
        record,
        integrity=str(integrity) if integrity is not None else "",
        key=key,
    ):
        raise ValueError(
            "integrity signature does not match this Mono365 version "
            "(records signed before mutable-field HMAC support, or tampered fields, "
            "must be re-scheduled; automatic re-signing is not performed)"
        )
    return record


@contextlib.contextmanager
def _store_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a+b") as lock_handle:
        _acquire_file_lock(lock_handle)
        try:
            yield
        finally:
            _release_file_lock(lock_handle)


def _acquire_file_lock(handle) -> None:  # noqa: ANN001
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _release_file_lock(handle) -> None:  # noqa: ANN001
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _restrict_permissions(path: Path) -> None:
    if sys.platform == "win32":
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        return
