"""Append-only local operational audit log (non-secret)."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import MISSING, asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

from mono365.actions.definitions import (
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
)
from mono365.actions.plan import ActionExecutionResult, ActionPlan, ActionTargetResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuditRecord:
    operation_id: str
    action_id: str
    action_label: str
    tenant_id: str
    operator_object_id: str
    operator_upn: str | None
    started_at: str
    completed_at: str
    target_object_id: str | None
    target_upn: str | None
    target_display_name: str | None
    origin: str | None
    pre_state: str | None
    requested_change: str | None
    outcome: str
    verification: str
    safe_error: str | None
    request_id: str | None
    input_token: str | None = None
    target_type: str | None = None
    target_serial_number: str | None = None
    service: str | None = None
    exchange_resource_type: str | None = None
    exchange_resource_identity: str | None = None
    delegate_identity: str | None = None
    permission_type: str | None = None


_REQUIRED_AUDIT_FIELD_NAMES = frozenset(
    field.name
    for field in fields(AuditRecord)
    if field.default is MISSING and field.default_factory is MISSING
)


class ActionAuditStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def append_execution(
        self,
        plan: ActionPlan,
        execution: ActionExecutionResult,
    ) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        started = plan.created_at.isoformat()
        completed = execution.completed_at.isoformat()
        operator_upn = plan.operator.user_principal_name
        lines: list[str] = []
        for result in execution.target_results:
            target = result.target
            record = AuditRecord(
                operation_id=plan.operation_id,
                action_id=plan.action_id,
                action_label=plan.action_label,
                tenant_id=plan.tenant_id,
                operator_object_id=plan.operator.object_id,
                operator_upn=operator_upn,
                started_at=started,
                completed_at=completed,
                target_object_id=target.object_id,
                target_upn=target.user_principal_name,
                target_display_name=target.display_name,
                origin=target.origin.value if target.origin else None,
                pre_state=result.pre_state,
                requested_change=result.requested_change,
                outcome=result.outcome.value,
                verification=result.verification.value,
                safe_error=result.safe_error,
                request_id=result.request_id,
                input_token=target.input_token,
                target_type=target.target_type,
                target_serial_number=target.serial_number,
                service=(
                    "intune_managed_device"
                    if plan.action_id == ACTION_DELETE_INTUNE_DEVICES
                    else "windows_autopilot"
                    if plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES
                    else "exchange_online"
                    if plan.action_id
                    in {
                        ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
                        ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
                        ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
                    }
                    else None
                ),
                exchange_resource_type=(
                    "shared_mailbox"
                    if plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS
                    else "distribution_list"
                    if plan.action_id
                    in {
                        ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
                        ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
                    }
                    else None
                ),
                exchange_resource_identity=target.exchange_mailbox_identity,
                delegate_identity=target.exchange_delegate_identity,
                permission_type=target.exchange_permission_kind,
            )
            lines.append(json.dumps(asdict(record), separators=(",", ":")))
        with self._path.open("a", encoding="utf-8") as handle:
            for line in lines:
                handle.write(line + "\n")

    def read_recent_records(
        self,
        *,
        limit: int = 50,
        max_bytes_from_end: int = 64 * 1024 * 1024,
    ) -> tuple[AuditRecord, ...]:
        """Load up to ``limit`` newest valid records without reading the whole file.

        Reads at most ``max_bytes_from_end`` bytes from the end of the JSONL file,
        then walks lines from bottom to top. Skips malformed lines without truncating
        the audit file. If the file is smaller than the read window, the entire file
        is processed (same observable behavior as the previous full-read ``recent``
        for typical small logs).

        Does not write or truncate the audit file on parse failure.
        """
        if not self._path.exists():
            return ()
        try:
            size = self._path.stat().st_size
        except OSError:
            logger.warning("Audit log not readable: %s", self._path, exc_info=True)
            return ()
        if size <= 0:
            return ()

        chunk = min(size, max(1, max_bytes_from_end))
        while chunk <= size:
            rows = self._parse_records_from_file_tail(size, chunk, limit)
            if len(rows) >= limit or chunk >= size:
                return tuple(rows[:limit])
            chunk = min(size, max(chunk * 2, chunk + 512 * 1024))

        return ()

    def _parse_records_from_file_tail(
        self,
        file_size: int,
        read_size: int,
        limit: int,
    ) -> list[AuditRecord]:
        try:
            with self._path.open("rb") as handle:
                handle.seek(-read_size, os.SEEK_END)
                raw = handle.read(read_size)
        except OSError:
            logger.warning("Audit log read failed: %s", self._path, exc_info=True)
            return []

        if read_size < file_size:
            first_nl = raw.find(b"\n")
            if first_nl != -1:
                raw = raw[first_nl + 1 :]
            else:
                return []

        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        rows: list[AuditRecord] = []

        for line in reversed(lines):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                logger.warning(
                    "Skipping audit log line (tail): malformed_json near file end region"
                )
                continue
            if not isinstance(payload, dict):
                logger.warning(
                    "Skipping audit log line (tail): non_object",
                )
                continue
            record = _audit_record_from_payload(payload)
            if record is None:
                logger.warning(
                    "Skipping audit log line (tail): invalid_audit_record",
                )
                continue
            rows.append(record)
            if len(rows) >= limit:
                break

        return rows

    def read_newest_first_page(
        self,
        offset: int,
        page_size: int,
        *,
        max_bytes_from_end: int = 256 * 1024 * 1024,
    ) -> tuple[AuditRecord, ...]:
        """Return a slice of persisted audit rows in newest-first order."""
        if offset < 0 or page_size <= 0:
            return ()
        batch = self.read_recent_records(
            limit=offset + page_size,
            max_bytes_from_end=max_bytes_from_end,
        )
        return batch[offset : offset + page_size]

    def has_more_older_rows(self, loaded_count: int) -> bool:
        """True if at least one additional valid row exists beyond the first ``loaded_count`` newest."""
        if loaded_count < 0:
            return False
        return len(self.read_recent_records(limit=loaded_count + 1)) > loaded_count

    def recent(self, limit: int = 50) -> tuple[AuditRecord, ...]:
        return self.read_recent_records(
            limit=limit,
            max_bytes_from_end=256 * 1024 * 1024,
        )


def _audit_record_from_payload(payload: dict[str, object]) -> AuditRecord | None:
    if not _REQUIRED_AUDIT_FIELD_NAMES.issubset(payload.keys()):
        return None

    kwargs: dict[str, object] = {}
    for field in fields(AuditRecord):
        if field.name not in payload:
            if field.default is not MISSING or field.default_factory is not MISSING:
                continue
            return None
        parsed = _parse_audit_field(field.name, payload[field.name])
        if parsed is _INVALID:
            return None
        kwargs[field.name] = parsed

    try:
        return AuditRecord(**kwargs)  # type: ignore[arg-type]
    except TypeError:
        return None


_INVALID = object()


def _parse_audit_field(name: str, value: object) -> object:
    nullable = name in _NULLABLE_AUDIT_STRING_FIELDS
    if value is None:
        if nullable or name in _OPTIONAL_AUDIT_STRING_FIELDS:
            return None
        return _INVALID
    if not isinstance(value, str):
        return _INVALID
    return value


_NULLABLE_AUDIT_STRING_FIELDS = frozenset(
    {
        "operator_upn",
        "target_object_id",
        "target_upn",
        "target_display_name",
        "origin",
        "pre_state",
        "requested_change",
        "safe_error",
        "request_id",
        "input_token",
        "target_type",
        "target_serial_number",
        "service",
        "exchange_resource_type",
        "exchange_resource_identity",
        "delegate_identity",
        "permission_type",
    }
)

_OPTIONAL_AUDIT_STRING_FIELDS = frozenset(
    {
        "input_token",
        "target_type",
        "target_serial_number",
        "service",
        "exchange_resource_type",
        "exchange_resource_identity",
        "delegate_identity",
        "permission_type",
    }
)
