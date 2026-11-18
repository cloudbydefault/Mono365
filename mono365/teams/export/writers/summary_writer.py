"""summary.json writer."""

from __future__ import annotations

import json
from pathlib import Path

from mono365.teams.export.constants import EXPORT_DISCLAIMER
from mono365.teams.export.models import (
    FrozenExportWindow,
    TeamsExportProgress,
    TeamsExportStatus,
    VerifiedExportUser,
)


def write_summary_json(
    path: Path,
    *,
    user: VerifiedExportUser,
    window: FrozenExportWindow,
    status: TeamsExportStatus,
    progress: TeamsExportProgress,
    chat_count: int,
    orphan_count: int,
    formats: frozenset[str],
) -> None:
    payload = {
        "status": status.value,
        "disclaimer": EXPORT_DISCLAIMER,
        "user": {
            "objectId": user.object_id,
            "userPrincipalName": user.user_principal_name,
            "tenantId": user.tenant_id,
            "displayName": user.display_name,
        },
        "window": {
            "frozenAtUtc": window.frozen_at_utc.isoformat(),
            "createdStartUtc": (
                window.created_start_utc.isoformat()
                if window.created_start_utc
                else None
            ),
            "createdEndExclusiveUtc": (
                window.created_end_exclusive_utc.isoformat()
                if window.created_end_exclusive_utc
                else None
            ),
            "graphLastModifiedLowerUtc": window.graph_last_modified_lower_utc.isoformat(),
            "localTimezone": window.local_timezone,
        },
        "progress": {
            "pagesFetched": progress.pages_fetched,
            "messagesRead": progress.messages_read,
            "messagesKept": progress.messages_kept,
            "messagesSkippedOutOfRange": progress.messages_skipped_out_of_range,
            "messagesSkippedMissingTimestamp": progress.messages_skipped_missing_timestamp,
        },
        "chatCount": chat_count,
        "orphanCount": orphan_count,
        "outputFormats": sorted(formats),
        "completeHistoricalArchive": False,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")