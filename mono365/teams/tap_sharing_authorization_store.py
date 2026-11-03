"""Persistent operator opt-in for real Teams TAP sharing (non-secret)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from mono365.core.paths import get_app_paths

_STORE_VERSION = 1


@dataclass(frozen=True, slots=True)
class TapSharingAuthorizationRecord:
    tenant_id: str
    operator_object_id: str
    enabled: bool
    updated_at: datetime


class TapSharingAuthorizationStoreError(RuntimeError):
    """Stored TAP sharing authorization could not be read or written."""


def default_tap_sharing_authorization_store() -> TapSharingAuthorizationStore:
    return TapSharingAuthorizationStore(
        get_app_paths().teams_tap_sharing_authorization_file
    )


class TapSharingAuthorizationStore:
    """JSON store keyed by tenant ID and operator object ID."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def load_records(self) -> tuple[TapSharingAuthorizationRecord, ...]:
        if not self._path.exists():
            return ()
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise TapSharingAuthorizationStoreError(
                f"Could not read TAP sharing authorization from {self._path}"
            ) from error
        if not isinstance(payload, dict):
            raise TapSharingAuthorizationStoreError(
                f"TAP sharing authorization in {self._path} must be a JSON object"
            )
        version = payload.get("version")
        if version not in (None, _STORE_VERSION):
            raise TapSharingAuthorizationStoreError(
                f"Unsupported TAP sharing authorization version: {version!r}"
            )
        if "records" not in payload:
            raise TapSharingAuthorizationStoreError(
                "TAP sharing authorization must include a records array"
            )
        raw_records = payload["records"]
        if raw_records is None:
            raise TapSharingAuthorizationStoreError(
                "TAP sharing authorization records must not be null"
            )
        if not isinstance(raw_records, list):
            raise TapSharingAuthorizationStoreError(
                "TAP sharing authorization records must be a JSON array"
            )
        if not raw_records:
            return ()
        records: list[TapSharingAuthorizationRecord] = []
        for index, item in enumerate(raw_records):
            try:
                records.append(_record_from_mapping(item))
            except ValueError as error:
                raise TapSharingAuthorizationStoreError(
                    f"Invalid TAP sharing authorization record at index {index}"
                ) from error
        return tuple(records)

    def get_record(
        self,
        *,
        tenant_id: str,
        operator_object_id: str,
    ) -> TapSharingAuthorizationRecord | None:
        tenant_key = _try_canonical_uuid(tenant_id, "tenant_id")
        operator_key = _try_canonical_uuid(operator_object_id, "operator_object_id")
        if tenant_key is None or operator_key is None:
            return None
        tenant_key = tenant_key.casefold()
        operator_key = operator_key.casefold()
        for record in self.load_records():
            if (
                record.tenant_id.casefold() == tenant_key
                and record.operator_object_id.casefold() == operator_key
            ):
                return record
        return None

    def set_enabled(
        self,
        *,
        tenant_id: str,
        operator_object_id: str,
        enabled: bool,
        updated_at: datetime | None = None,
    ) -> TapSharingAuthorizationRecord:
        tenant = _canonical_uuid(tenant_id, "tenant_id")
        operator = _canonical_uuid(operator_object_id, "operator_object_id")
        stamp = updated_at or datetime.now(timezone.utc)
        if stamp.tzinfo is None:
            raise ValueError("updated_at must be timezone-aware UTC")
        new_record = TapSharingAuthorizationRecord(
            tenant_id=tenant,
            operator_object_id=operator,
            enabled=enabled,
            updated_at=stamp,
        )
        records = list(self.load_records())
        replaced = False
        for index, existing in enumerate(records):
            if (
                existing.tenant_id.casefold() == tenant.casefold()
                and existing.operator_object_id.casefold() == operator.casefold()
            ):
                records[index] = new_record
                replaced = True
                break
        if not replaced:
            records.append(new_record)
        self._save_records(tuple(records))
        return new_record

    def _save_records(self, records: tuple[TapSharingAuthorizationRecord, ...]) -> None:
        payload = {
            "version": _STORE_VERSION,
            "records": [_record_to_mapping(record) for record in records],
        }
        body = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        temporary = self._path.with_suffix(f"{self._path.suffix}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(body, encoding="utf-8")
            temporary.replace(self._path)
        except OSError as error:
            raise TapSharingAuthorizationStoreError(
                f"Could not save TAP sharing authorization to {self._path}"
            ) from error
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass


def _record_from_mapping(values: object) -> TapSharingAuthorizationRecord:
    if not isinstance(values, dict):
        raise ValueError("record must be an object")
    enabled = values.get("enabled")
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    updated_raw = values.get("updated_at")
    if not isinstance(updated_raw, str) or not updated_raw.strip():
        raise ValueError("updated_at must be a non-empty ISO-8601 string")
    updated_at = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
    if updated_at.tzinfo is None:
        raise ValueError("updated_at must include timezone information")
    return TapSharingAuthorizationRecord(
        tenant_id=_canonical_uuid(values.get("tenant_id"), "tenant_id"),
        operator_object_id=_canonical_uuid(
            values.get("operator_object_id"),
            "operator_object_id",
        ),
        enabled=enabled,
        updated_at=updated_at,
    )


def _record_to_mapping(record: TapSharingAuthorizationRecord) -> dict[str, Any]:
    return {
        "enabled": record.enabled,
        "operator_object_id": record.operator_object_id,
        "tenant_id": record.tenant_id,
        "updated_at": record.updated_at.astimezone(timezone.utc).isoformat(),
    }


def _canonical_uuid(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    try:
        return str(UUID(value.strip()))
    except ValueError as error:
        raise ValueError(f"{field} must be a UUID") from error


def _try_canonical_uuid(value: object, field: str) -> str | None:
    try:
        return _canonical_uuid(value, field)
    except ValueError:
        return None
