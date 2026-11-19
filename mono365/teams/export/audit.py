"""Teams Chat Export activity metadata (no message content)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from mono365.actions.audit import ActionAuditStore, AuditRecord

ACTION_ID_TEAMS_EXPORT = "teams.export_chats"
ACTION_LABEL_TEAMS_EXPORT = "Export Teams Chats"


@dataclass(frozen=True, slots=True)
class TeamsExportAuditPayload:
    tenant_id: str
    operator_object_id: str
    operator_upn: str | None
    target_object_id: str
    target_upn: str
    target_display_name: str | None
    date_scope: str
    output_formats: str
    outcome: str
    messages_read: int
    messages_kept: int
    messages_skipped: int
    chat_count: int
    export_dir: str | None
    safe_error: str | None = None


def append_teams_export_audit(
    store: ActionAuditStore,
    payload: TeamsExportAuditPayload,
    *,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> None:
    started = started_at or datetime.now(timezone.utc)
    completed = completed_at or datetime.now(timezone.utc)
    record = AuditRecord(
        operation_id=uuid.uuid4().hex,
        action_id=ACTION_ID_TEAMS_EXPORT,
        action_label=ACTION_LABEL_TEAMS_EXPORT,
        tenant_id=payload.tenant_id,
        operator_object_id=payload.operator_object_id,
        operator_upn=payload.operator_upn,
        started_at=started.isoformat(),
        completed_at=completed.isoformat(),
        target_object_id=payload.target_object_id,
        target_upn=payload.target_upn,
        target_display_name=payload.target_display_name,
        origin="teams_export",
        pre_state=payload.date_scope,
        requested_change=payload.output_formats,
        outcome=payload.outcome,
        verification="none",
        safe_error=payload.safe_error,
        request_id=None,
        service="teams_chat_export",
    )
    path: Path = store.path
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(
        {
            **{k: getattr(record, k) for k in record.__dataclass_fields__},
            "messages_read": payload.messages_read,
            "messages_kept": payload.messages_kept,
            "messages_skipped": payload.messages_skipped,
            "chat_count": payload.chat_count,
            "export_dir": payload.export_dir,
        },
        separators=(",", ":"),
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")