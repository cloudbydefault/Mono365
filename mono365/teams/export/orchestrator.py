"""Teams chat export orchestration."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from mono365.teams.export.constants import (
    CHAT_INDEX_CSV_FILENAME,
    CHATS_SUBDIR,
    INDEX_HTML_FILENAME,
    MESSAGES_CSV_FILENAME,
    ORPHAN_TRANSCRIPT_FILENAME,
    ORPHANS_SUBDIR,
    RAW_JSON_FILENAME,
    SUMMARY_JSON_FILENAME,
)
from mono365.teams.export.date_range import freeze_export_window, graph_filter_last_modified_lower
from mono365.teams.export.errors import (
    TeamsExportCancelledError,
    TeamsExportError,
    TeamsExportNotAuthorizedError,
    TeamsExportTenantMismatchError,
)
from mono365.teams.export.graph_client import TeamsExportGraphClient
from mono365.teams.export.models import (
    ExportOutputFormat,
    FrozenExportWindow,
    TeamsExportAuthorization,
    TeamsExportProgress,
    TeamsExportRequest,
    TeamsExportResult,
    TeamsExportStatus,
)
from mono365.teams.export.normalize import (
    message_in_export_window,
    normalize_graph_message,
)
from mono365.teams.export.paths import (
    finalize_staging_dir,
    mark_staging_cancelled,
    mark_staging_failed,
    prepare_staging_dir,
    resolve_under_root,
    safe_chat_filename,
)
from mono365.teams.export.writers.csv_writer import ChatIndexCsvWriter, MessagesCsvWriter
from mono365.teams.export.writers.html_writer import (
    write_chat_transcript_from_jsonl,
    write_index_html,
)
from mono365.teams.export.writers.json_writer import ChatJsonlWriter, StreamingRawJsonArrayWriter
from mono365.teams.export.writers.summary_writer import write_summary_json

_logger = logging.getLogger(__name__)


@dataclass
class _ChatSink:
    jsonl: ChatJsonlWriter
    message_count: int = 0
    first_created: datetime | None = None
    last_created: datetime | None = None

    def record(self, created: datetime | None) -> None:
        self.message_count += 1
        if created is None:
            return
        if self.first_created is None or created < self.first_created:
            self.first_created = created
        if self.last_created is None or created > self.last_created:
            self.last_created = created


@dataclass
class TeamsChatExportOrchestrator:
    graph: TeamsExportGraphClient
    local_timezone: str = "UTC"

    def run(
        self,
        request: TeamsExportRequest,
        *,
        progress_callback: Callable[[TeamsExportProgress], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        frozen_at: datetime | None = None,
    ) -> TeamsExportResult:
        self._validate_request(request)
        window = freeze_export_window(
            request.date_spec,
            frozen_at=frozen_at,
            local_tz=self.local_timezone,
        )
        output_root = request.output_root or Path.cwd() / "teams-export"
        staging = prepare_staging_dir(output_root)
        progress = TeamsExportProgress()
        chat_sinks: dict[str, _ChatSink] = {}
        orphan_sink: _ChatSink | None = None
        raw_writer: StreamingRawJsonArrayWriter | None = None
        csv_writer: MessagesCsvWriter | None = None

        try:
            if ExportOutputFormat.RAW_JSON in request.output_formats:
                raw_writer = StreamingRawJsonArrayWriter(
                    staging / RAW_JSON_FILENAME
                )
            if ExportOutputFormat.MESSAGES_CSV in request.output_formats:
                csv_writer = MessagesCsvWriter(staging / MESSAGES_CSV_FILENAME)

            filter_expr = graph_filter_last_modified_lower(window)
            for page in self.graph.iter_message_pages(
                request.user.object_id,
                filter_expr=filter_expr,
                cancel_check=cancel_check,
            ):
                if cancel_check and cancel_check():
                    raise TeamsExportCancelledError()
                progress = TeamsExportProgress(
                    pages_fetched=progress.pages_fetched + 1,
                    messages_read=progress.messages_read,
                    messages_kept=progress.messages_kept,
                    messages_skipped_out_of_range=progress.messages_skipped_out_of_range,
                )
                for item in page:
                    progress = TeamsExportProgress(
                        pages_fetched=progress.pages_fetched,
                        messages_read=progress.messages_read + 1,
                        messages_kept=progress.messages_kept,
                        messages_skipped_out_of_range=progress.messages_skipped_out_of_range,
                    )
                    message = normalize_graph_message(item)
                    if not message_in_export_window(message, window):
                        progress = TeamsExportProgress(
                            pages_fetched=progress.pages_fetched,
                            messages_read=progress.messages_read,
                            messages_kept=progress.messages_kept,
                            messages_skipped_out_of_range=progress.messages_skipped_out_of_range
                            + 1,
                        )
                        continue
                    progress = TeamsExportProgress(
                        pages_fetched=progress.pages_fetched,
                        messages_read=progress.messages_read,
                        messages_kept=progress.messages_kept + 1,
                        messages_skipped_out_of_range=progress.messages_skipped_out_of_range,
                    )
                    if raw_writer is not None:
                        raw_writer.write_object(item)
                    if csv_writer is not None:
                        csv_writer.write_message(message)

                    if message.chat_id:
                        if message.chat_id not in chat_sinks:
                            jsonl_path = resolve_under_root(
                                staging,
                                "_jsonl",
                                f"{_hash_chat_id(message.chat_id)}.jsonl",
                            )
                            chat_sinks[message.chat_id] = _ChatSink(
                                jsonl=ChatJsonlWriter(jsonl_path)
                            )
                        sink = chat_sinks[message.chat_id]
                    else:
                        if orphan_sink is None:
                            orphan_sink = self._open_orphan_sink(staging)
                        sink = orphan_sink
                    sink.jsonl.write(item)
                    sink.record(message.created_at)

                if progress_callback:
                    progress_callback(progress)

            self._flush_chat_sinks(chat_sinks, orphan_sink)
            if raw_writer is not None:
                raw_writer.flush()
            if csv_writer is not None:
                csv_writer.flush()
            self._finalize_outputs(
                staging,
                request=request,
                window=window,
                progress=progress,
                chat_sinks=chat_sinks,
                orphan_sink=orphan_sink,
            )
            finalize_staging_dir(staging, output_root)
            return TeamsExportResult(
                status=TeamsExportStatus.COMPLETE,
                staging_dir=staging,
                final_dir=staging,
                window=window,
                progress=progress,
                chat_count=len(chat_sinks),
                orphan_count=orphan_sink.message_count if orphan_sink else 0,
            )
        except TeamsExportCancelledError as error:
            mark_staging_cancelled(staging)
            return TeamsExportResult(
                status=TeamsExportStatus.CANCELLED,
                staging_dir=staging,
                final_dir=None,
                window=window,
                progress=progress,
                message=error.message,
            )
        except Exception as error:
            if isinstance(error, TeamsExportError):
                reason = error.message
            else:
                reason = type(error).__name__
            mark_staging_failed(staging, reason)
            _logger.warning("Teams export failed: %s", type(error).__name__)
            status = TeamsExportStatus.FAILED
            if progress.messages_kept > 0:
                status = TeamsExportStatus.PARTIAL
            return TeamsExportResult(
                status=status,
                staging_dir=staging,
                final_dir=None,
                window=window,
                progress=progress,
                message=reason,
            )
        finally:
            if raw_writer is not None:
                raw_writer.close()
            if csv_writer is not None:
                csv_writer.close()
            for state in chat_sinks.values():
                state.jsonl.close()
            if orphan_sink is not None:
                orphan_sink.jsonl.close()

    def _validate_request(self, request: TeamsExportRequest) -> None:
        auth = request.authorization
        if not auth.authorized:
            raise TeamsExportNotAuthorizedError()
        if auth.tenant_id.strip().casefold() != request.user.tenant_id.strip().casefold():
            raise TeamsExportTenantMismatchError()

    def _flush_chat_sinks(
        self,
        chat_sinks: dict[str, _ChatSink],
        orphan_sink: _ChatSink | None,
    ) -> None:
        for state in chat_sinks.values():
            state.jsonl.flush()
        if orphan_sink is not None:
            orphan_sink.jsonl.flush()

    def _open_orphan_sink(self, staging: Path) -> _ChatSink:
        jsonl_path = resolve_under_root(staging, "_jsonl", "orphans.jsonl")
        return _ChatSink(jsonl=ChatJsonlWriter(jsonl_path))

    def _finalize_outputs(
        self,
        staging: Path,
        *,
        request: TeamsExportRequest,
        window: FrozenExportWindow,
        progress: TeamsExportProgress,
        chat_sinks: dict[str, _ChatSink],
        orphan_sink: _ChatSink | None,
    ) -> None:
        formats = request.output_formats
        chat_rows: list[tuple[str, str, int]] = []
        chats_dir = resolve_under_root(staging, CHATS_SUBDIR)

        if ExportOutputFormat.CHAT_TRANSCRIPTS in formats:
            for chat_id, state in sorted(chat_sinks.items()):
                filename = safe_chat_filename(chat_id)
                transcript = resolve_under_root(chats_dir, filename)
                write_chat_transcript_from_jsonl(
                    transcript,
                    state.jsonl.path,
                    title=f"Chat {chat_id}",
                )
                rel = f"{CHATS_SUBDIR}/{filename}"
                chat_rows.append((chat_id, rel, state.message_count))

        orphan_rel: str | None = None
        if orphan_sink and orphan_sink.message_count > 0:
            if ExportOutputFormat.CHAT_TRANSCRIPTS in formats:
                orphans_dir = resolve_under_root(staging, ORPHANS_SUBDIR)
                transcript = resolve_under_root(
                    orphans_dir, ORPHAN_TRANSCRIPT_FILENAME
                )
                write_chat_transcript_from_jsonl(
                    transcript,
                    orphan_sink.jsonl.path,
                    title="Messages without chatId",
                )
                orphan_rel = f"{ORPHANS_SUBDIR}/{ORPHAN_TRANSCRIPT_FILENAME}"

        if ExportOutputFormat.CHAT_INDEX_CSV in formats:
            index_csv = ChatIndexCsvWriter(staging / CHAT_INDEX_CSV_FILENAME)
            for chat_id, rel, count in chat_rows:
                state = chat_sinks[chat_id]
                index_csv.write_row(
                    chat_id=chat_id,
                    message_count=count,
                    transcript_file=rel,
                    first_created=_iso(state.first_created),
                    last_created=_iso(state.last_created),
                )
            index_csv.close()

        if ExportOutputFormat.INDEX_HTML in formats:
            write_index_html(
                staging / INDEX_HTML_FILENAME,
                user=request.user,
                window=window,
                chat_rows=chat_rows,
                orphan_transcript=orphan_rel,
            )

        if ExportOutputFormat.SUMMARY_JSON in formats:
            write_summary_json(
                staging / SUMMARY_JSON_FILENAME,
                user=request.user,
                window=window,
                status=TeamsExportStatus.COMPLETE,
                progress=progress,
                chat_count=len(chat_sinks),
                orphan_count=orphan_sink.message_count if orphan_sink else 0,
                formats=frozenset(f.value for f in formats),
            )


def _hash_chat_id(chat_id: str) -> str:
    return hashlib.sha256(chat_id.encode("utf-8")).hexdigest()[:32]


def _iso(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()