"""Export request and result models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from pathlib import Path


class ExportDateRangeKind(str, Enum):
    LAST_7 = "last_7"
    LAST_15 = "last_15"
    LAST_30 = "last_30"
    LAST_90 = "last_90"
    LAST_180 = "last_180"
    LAST_365 = "last_365"
    CUSTOM_DAYS = "custom_days"
    CUSTOM_DATES = "custom_dates"
    ALL = "all"


class ExportOutputFormat(str, Enum):
    RAW_JSON = "raw_json"
    MESSAGES_CSV = "messages_csv"
    CHAT_INDEX_CSV = "chat_index_csv"
    INDEX_HTML = "index_html"
    SUMMARY_JSON = "summary_json"
    CHAT_TRANSCRIPTS = "chat_transcripts"

    @classmethod
    def all_formats(cls) -> frozenset[ExportOutputFormat]:
        return frozenset(cls)


class TeamsExportStatus(str, Enum):
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    FAILED = "failed"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True)
class VerifiedExportUser:
    """User selected for export (Milestone C will populate via assisted resolution)."""

    object_id: str
    user_principal_name: str
    tenant_id: str
    display_name: str | None = None


@dataclass(frozen=True, slots=True)
class TeamsExportAuthorization:
    """Explicit operator consent for app-only retrieval (not wired to UI in Milestone A)."""

    tenant_id: str
    authorized: bool = False
    deployment_client_id: str | None = None
    export_app_client_id: str | None = None
    graph_session_generation: int | None = None
    operator_object_id: str | None = None

    def invalidate_fields(self) -> TeamsExportAuthorization:
        from dataclasses import replace

        return replace(self, authorized=False)


@dataclass(frozen=True, slots=True)
class TeamsExportDateSpec:
    kind: ExportDateRangeKind = ExportDateRangeKind.LAST_30
    custom_day_count: int | None = None
    custom_start: date | None = None
    custom_end: date | None = None


@dataclass(frozen=True, slots=True)
class FrozenExportWindow:
    """Time window frozen at export start."""

    frozen_at_utc: datetime
    created_start_utc: datetime | None
    created_end_exclusive_utc: datetime | None
    graph_last_modified_lower_utc: datetime
    local_timezone: str


@dataclass(frozen=True, slots=True)
class TeamsExportRequest:
    user: VerifiedExportUser
    authorization: TeamsExportAuthorization
    date_spec: TeamsExportDateSpec = field(default_factory=TeamsExportDateSpec)
    output_formats: frozenset[ExportOutputFormat] = field(
        default_factory=ExportOutputFormat.all_formats
    )
    output_root: Path | None = None
    frozen_window: FrozenExportWindow | None = None


@dataclass(frozen=True, slots=True)
class TeamsExportProgress:
    pages_fetched: int = 0
    messages_read: int = 0
    messages_kept: int = 0
    messages_skipped_out_of_range: int = 0
    messages_skipped_missing_timestamp: int = 0


@dataclass(frozen=True, slots=True)
class TeamsExportResult:
    status: TeamsExportStatus
    staging_dir: Path | None
    final_dir: Path | None
    window: FrozenExportWindow | None
    progress: TeamsExportProgress
    message: str | None = None
    chat_count: int = 0
    orphan_count: int = 0