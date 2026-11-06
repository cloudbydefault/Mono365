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
from mono365.actions.audit_search import audit_record_text_match, normalize_audit_search_needle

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


@dataclass(frozen=True, slots=True)
class AuditPageReadResult:
    """Result of reading one page of audit rows (for background / UI threads).

    ``has_more`` is true when at least one additional valid row exists beyond this page
    within the same bounded tail scan (no second pass).

    ``history_incomplete`` is true when the audit file is larger than ``max_bytes_from_end``
    and the reader stopped before scanning the whole file — older rows may exist beyond
    the loaded window until the scan grows to cover the full file.
    """

    rows: tuple[AuditRecord, ...]
    offset: int
    page_size: int
    has_more: bool
    read_error: str | None
    file_missing: bool
    file_empty: bool
    history_incomplete: bool


@dataclass(frozen=True, slots=True)
class AuditTailSearchResult:
    """Background tail text search — unified with Activity text matching."""

    rows: tuple[AuditRecord, ...]
    read_error: str | None
    needle: str
    max_bytes_from_end: int
    file_size: int
    tail_window_bytes: int
    """Byte length of the tail region actually scanned (equals ``file_size`` when fully scanned)."""
    history_incomplete: bool
    """True when ``file_size`` exceeds ``max_bytes_from_end`` and the scan stopped at that cap."""


@dataclass(slots=True)
class _RecentReadBundle:
    rows: tuple[AuditRecord, ...]
    reason: str
    file_size: int
    chunk: int
    read_error: str | None = None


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
        bundle = self._read_recent_records_impl(
            limit=limit,
            max_bytes_from_end=max_bytes_from_end,
        )
        return bundle.rows

    def _read_recent_records_impl(
        self,
        *,
        limit: int,
        max_bytes_from_end: int,
    ) -> _RecentReadBundle:
        if not self._path.exists():
            return _RecentReadBundle((), "missing", 0, 0, None)
        try:
            size = self._path.stat().st_size
        except OSError as exc:
            logger.warning("Audit log not readable: %s", self._path, exc_info=True)
            return _RecentReadBundle((), "stat_error", 0, 0, str(exc))
        if size <= 0:
            return _RecentReadBundle((), "empty", size, 0, None)

        chunk = min(size, max(1, max_bytes_from_end))
        while chunk <= size:
            rows, parse_error = self._parse_records_from_file_tail(size, chunk, limit)
            if parse_error is not None:
                return _RecentReadBundle((), "tail_read_error", size, chunk, parse_error)
            if len(rows) >= limit or chunk >= size:
                return _RecentReadBundle(tuple(rows[:limit]), "ok", size, chunk, None)
            chunk = min(size, max(chunk * 2, chunk + 512 * 1024))

        return _RecentReadBundle((), "ok", size, chunk, None)

    def _parse_records_from_file_tail(
        self,
        file_size: int,
        read_size: int,
        limit: int | None,
    ) -> tuple[list[AuditRecord], str | None]:
        """Return valid records from a tail byte window, **newest first**.

        ``limit`` caps how many records are returned (after ordering newest-first),
        or ``None`` for no cap (used by tail search).
        """
        try:
            with self._path.open("rb") as handle:
                handle.seek(-read_size, os.SEEK_END)
                raw = handle.read(read_size)
        except OSError as exc:
            logger.warning("Audit log read failed: %s", self._path, exc_info=True)
            return [], str(exc)

        chunk_start = file_size - read_size
        if read_size < file_size:
            first_nl = raw.find(b"\n")
            if first_nl != -1:
                raw = raw[first_nl + 1 :]
                chunk_start = chunk_start + first_nl + 1
            else:
                return [], None

        ordered: list[AuditRecord] = []
        offset = 0
        while offset < len(raw):
            line_end = raw.find(b"\n", offset)
            if line_end == -1:
                line_bytes = raw[offset:]
                next_offset = len(raw)
            else:
                line_bytes = raw[offset:line_end]
                next_offset = line_end + 1
            stripped = line_bytes.strip()
            if stripped:
                try:
                    payload = json.loads(stripped.decode("utf-8"))
                except json.JSONDecodeError:
                    logger.warning(
                        "Skipping audit log line (tail): malformed_json near file end region"
                    )
                else:
                    if not isinstance(payload, dict):
                        logger.warning(
                            "Skipping audit log line (tail): non_object",
                        )
                    else:
                        record = _audit_record_from_payload(payload)
                        if record is None:
                            logger.warning(
                                "Skipping audit log line (tail): invalid_audit_record",
                            )
                        else:
                            ordered.append(record)
            offset = next_offset

        ordered.reverse()
        if limit is not None:
            return ordered[:limit], None
        return ordered, None

    def _parse_tail_record_line_offsets(
        self,
        file_size: int,
        read_size: int,
    ) -> tuple[list[tuple[AuditRecord, int]], str | None]:
        """All valid records in a tail window with **file byte offset** of each line (dedup key)."""
        try:
            with self._path.open("rb") as handle:
                handle.seek(-read_size, os.SEEK_END)
                raw = handle.read(read_size)
        except OSError as exc:
            logger.warning("Audit log read failed: %s", self._path, exc_info=True)
            return [], str(exc)

        chunk_start = file_size - read_size
        if read_size < file_size:
            first_nl = raw.find(b"\n")
            if first_nl != -1:
                raw = raw[first_nl + 1 :]
                chunk_start += first_nl + 1
            else:
                return [], None

        pairs: list[tuple[AuditRecord, int]] = []
        offset = 0
        while offset < len(raw):
            line_end = raw.find(b"\n", offset)
            if line_end == -1:
                line_bytes = raw[offset:]
                next_offset = len(raw)
            else:
                line_bytes = raw[offset:line_end]
                next_offset = line_end + 1
            line_start_file = chunk_start + offset
            stripped = line_bytes.strip()
            if stripped:
                try:
                    payload = json.loads(stripped.decode("utf-8"))
                except json.JSONDecodeError:
                    logger.warning(
                        "Skipping audit log line (tail): malformed_json near file end region"
                    )
                else:
                    if not isinstance(payload, dict):
                        logger.warning(
                            "Skipping audit log line (tail): non_object",
                        )
                    else:
                        record = _audit_record_from_payload(payload)
                        if record is None:
                            logger.warning(
                                "Skipping audit log line (tail): invalid_audit_record",
                            )
                        else:
                            pairs.append((record, line_start_file))
            offset = next_offset

        return pairs, None

    def read_newest_first_page(
        self,
        offset: int,
        page_size: int,
        *,
        max_bytes_from_end: int = 256 * 1024 * 1024,
    ) -> tuple[AuditRecord, ...]:
        """Return a slice of persisted audit rows in newest-first order."""
        return self.read_newest_first_page_result(
            offset,
            page_size,
            max_bytes_from_end=max_bytes_from_end,
        ).rows

    def read_newest_first_page_result(
        self,
        offset: int,
        page_size: int,
        *,
        max_bytes_from_end: int = 256 * 1024 * 1024,
    ) -> AuditPageReadResult:
        """Read one page plus ``has_more`` in a single pass (no extra full-file rescans)."""
        if offset < 0 or page_size <= 0:
            return AuditPageReadResult(
                rows=(),
                offset=offset,
                page_size=page_size,
                has_more=False,
                read_error=None,
                file_missing=False,
                file_empty=False,
                history_incomplete=False,
            )

        if not self._path.exists():
            return AuditPageReadResult(
                rows=(),
                offset=offset,
                page_size=page_size,
                has_more=False,
                read_error=None,
                file_missing=True,
                file_empty=False,
                history_incomplete=False,
            )

        try:
            size = self._path.stat().st_size
        except OSError as exc:
            logger.warning("Audit log not readable: %s", self._path, exc_info=True)
            return AuditPageReadResult(
                rows=(),
                offset=offset,
                page_size=page_size,
                has_more=False,
                read_error=str(exc),
                file_missing=False,
                file_empty=False,
                history_incomplete=False,
            )

        if size <= 0:
            return AuditPageReadResult(
                rows=(),
                offset=offset,
                page_size=page_size,
                has_more=False,
                read_error=None,
                file_missing=False,
                file_empty=True,
                history_incomplete=False,
            )

        need = offset + page_size + 1
        bundle = self._read_recent_records_impl(
            limit=need,
            max_bytes_from_end=max_bytes_from_end,
        )
        if bundle.read_error is not None:
            return AuditPageReadResult(
                rows=(),
                offset=offset,
                page_size=page_size,
                has_more=False,
                read_error=bundle.read_error,
                file_missing=False,
                file_empty=False,
                history_incomplete=False,
            )

        batch = bundle.rows
        page_rows = batch[offset : offset + page_size]
        has_more = len(batch) > offset + page_size
        history_incomplete = (
            bundle.file_size > max_bytes_from_end and bundle.chunk < bundle.file_size
        )

        return AuditPageReadResult(
            rows=page_rows,
            offset=offset,
            page_size=page_size,
            has_more=has_more,
            read_error=None,
            file_missing=False,
            file_empty=False,
            history_incomplete=history_incomplete,
        )

    def has_more_older_rows(self, loaded_count: int) -> bool:
        """True if at least one additional valid row exists beyond the first ``loaded_count`` newest."""
        if loaded_count < 0:
            return False
        return len(self.read_recent_records(limit=loaded_count + 1)) > loaded_count

    def search_records_in_tail(
        self,
        needle: str,
        *,
        max_rows: int = 500,
        max_bytes_from_end: int = 64 * 1024 * 1024,
    ) -> tuple[AuditRecord, ...]:
        """Backward-compatible wrapper — see ``search_records_in_tail_result``."""
        return self.search_records_in_tail_result(
            needle,
            max_rows=max_rows,
            max_bytes_from_end=max_bytes_from_end,
        ).rows

    def search_records_in_tail_result(
        self,
        needle: str,
        *,
        max_rows: int = 500,
        max_bytes_from_end: int = 64 * 1024 * 1024,
    ) -> AuditTailSearchResult:
        """Scan the audit tail in growing windows without re-reporting the same JSONL line twice."""
        needle_cf = normalize_audit_search_needle(needle)
        if not needle_cf:
            return AuditTailSearchResult(
                rows=(),
                read_error=None,
                needle=needle,
                max_bytes_from_end=max_bytes_from_end,
                file_size=0,
                tail_window_bytes=0,
                history_incomplete=False,
            )

        if not self._path.exists():
            return AuditTailSearchResult(
                rows=(),
                read_error=None,
                needle=needle,
                max_bytes_from_end=max_bytes_from_end,
                file_size=0,
                tail_window_bytes=0,
                history_incomplete=False,
            )

        try:
            size = self._path.stat().st_size
        except OSError as exc:
            logger.warning("Audit log not readable: %s", self._path, exc_info=True)
            return AuditTailSearchResult(
                rows=(),
                read_error=str(exc),
                needle=needle,
                max_bytes_from_end=max_bytes_from_end,
                file_size=0,
                tail_window_bytes=0,
                history_incomplete=False,
            )

        if size <= 0:
            return AuditTailSearchResult(
                rows=(),
                read_error=None,
                needle=needle,
                max_bytes_from_end=max_bytes_from_end,
                file_size=size,
                tail_window_bytes=0,
                history_incomplete=False,
            )

        seen_line: set[int] = set()
        matches: dict[int, AuditRecord] = {}
        chunk = min(size, max(1, max_bytes_from_end))

        while chunk <= size:
            pairs, parse_error = self._parse_tail_record_line_offsets(size, chunk)
            if parse_error is not None:
                return AuditTailSearchResult(
                    rows=(),
                    read_error=parse_error,
                    needle=needle,
                    max_bytes_from_end=max_bytes_from_end,
                    file_size=size,
                    tail_window_bytes=chunk,
                    history_incomplete=False,
                )
            for record, line_start in pairs:
                if line_start in seen_line:
                    continue
                seen_line.add(line_start)
                if audit_record_text_match(record, needle_cf):
                    matches[line_start] = record
                    if len(matches) >= max_rows:
                        ordered = sorted(matches.keys(), reverse=True)
                        rows = tuple(matches[k] for k in ordered[:max_rows])
                        hist_inc = size > max_bytes_from_end and chunk < size
                        return AuditTailSearchResult(
                            rows=rows,
                            read_error=None,
                            needle=needle,
                            max_bytes_from_end=max_bytes_from_end,
                            file_size=size,
                            tail_window_bytes=chunk,
                            history_incomplete=hist_inc,
                        )
            if chunk >= size:
                break
            chunk = min(size, max(chunk * 2, chunk + 512 * 1024))

        ordered = sorted(matches.keys(), reverse=True)
        rows = tuple(matches[k] for k in ordered[:max_rows])
        last_chunk = chunk if chunk <= size else size
        hist_inc = size > max_bytes_from_end and last_chunk < size
        return AuditTailSearchResult(
            rows=rows,
            read_error=None,
            needle=needle,
            max_bytes_from_end=max_bytes_from_end,
            file_size=size,
            tail_window_bytes=last_chunk,
            history_incomplete=hist_inc,
        )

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
