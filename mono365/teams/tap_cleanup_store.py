"""Persistent store for non-secret Teams TAP cleanup records."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Callable

from mono365.core.paths import get_app_paths
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord

_STORE_VERSION = 1


class TapMessageCleanupStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def load_records(self) -> tuple[TapMessageCleanupRecord, ...]:
        if not self._path.exists():
            return ()
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read cleanup records from {self._path}") from error
        if not isinstance(payload, dict):
            raise RuntimeError("Cleanup store must be a JSON object.")
        if payload.get("version") != _STORE_VERSION:
            raise RuntimeError("Unsupported cleanup store version.")
        raw_records = payload.get("records")
        if not isinstance(raw_records, list):
            return ()
        records: list[TapMessageCleanupRecord] = []
        for item in raw_records:
            if isinstance(item, dict):
                records.append(TapMessageCleanupRecord.from_mapping(item))
        return tuple(records)

    def save_records(self, records: tuple[TapMessageCleanupRecord, ...]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self._path.with_suffix(f"{self._path.suffix}.tmp")
        payload = {
            "version": _STORE_VERSION,
            "records": [record.to_mapping() for record in records],
        }
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self._path)
        _restrict_permissions(self._path)

    def upsert(self, record: TapMessageCleanupRecord) -> None:
        records = list(self.load_records())
        replaced = False
        for index, existing in enumerate(records):
            if existing.record_id == record.record_id:
                records[index] = record
                replaced = True
                break
        if not replaced:
            records.append(record)
        self.save_records(tuple(records))

    def get(self, record_id: str) -> TapMessageCleanupRecord | None:
        target = record_id.strip().casefold()
        for record in self.load_records():
            if record.record_id.casefold() == target:
                return record
        return None

    def replace_all(
        self,
        mutator: Callable[[tuple[TapMessageCleanupRecord, ...]], tuple[TapMessageCleanupRecord, ...]],
    ) -> None:
        self.save_records(mutator(self.load_records()))


def default_tap_cleanup_store() -> TapMessageCleanupStore:
    return TapMessageCleanupStore(get_app_paths().teams_tap_cleanup_file)


def _restrict_permissions(path: Path) -> None:
    if sys.platform == "win32":
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        return
