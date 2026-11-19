"""Teams chat export orchestration."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from mono365.teams.export.chat_sinks import BoundedChatSinkPool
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
from mono365.teams.export.identity import validate_entra_object_id
from mono365.teams.export.message_window import MessageSkipReason, classify_message_for_window
from mono365.teams.export.models import (
    ExportDateRangeKind,
    ExportOutputFormat,
    FrozenExportWindow,
    TeamsExportAuthorization,
    TeamsExportProgress,
    TeamsExportRequest,
    TeamsExportResult,
    TeamsExportStatus,
)
from mono365.teams.export.normalize import normalize_graph_message
from mono365.teams.export.paths import (
    build_export_directory_name,
    destroy_staging_dir,
    finalize_staging_dir,
    raise_if_staging_residual,
    mark_staging_cancelled,
    mark_staging_failed,
    prepare_staging_workspace,
    remove_temp_jsonl,
    resolve_under_root,
    safe_chat_transcript_filename,
    temp_jsonl_dir,
)
from mono365.teams.export.timezone_resolve import resolve_operator_timezone
from mono365.teams.export.writers.csv_writer import ChatIndexCsvWriter, MessagesCsvWriter
from mono365.teams.export.writers.html_writer import (
    write_chat_transcript_from_jsonl,
    write_index_html,
)
from mono365.teams.export.writers.json_writer import ChatJsonlWriter, StreamingRawJsonArrayWriter
from mono365.teams.export.writers.summary_writer import write_summary_json

_logger = logging.getLogger(__name__)


@dataclass
class _OrphanInventory:
    jsonl_path: Path
    writer: ChatJsonlWriter | None = None
    message_count: int = 0

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
            self.writer = None


@dataclass
class TeamsChatExportOrchestrator:
    graph: TeamsExportGraphClient
    local_timezone: str | None = None

    def run(
        self,
        request: TeamsExportRequest,
        *,
        progress_callback: Callable[[TeamsExportProgress], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        pre_publish_check: Callable[[], None] | None = None,
        phase_callback: Callable[[str], None] | None = None,
        frozen_at: datetime | None = None,
    ) -> TeamsExportResult:
        self._validate_request(request)
        user_id = validate_entra_object_id(request.user.object_id)
        if request.frozen_window is not None:
            window = request.frozen_window
        else:
            calendar_bound = request.date_spec.kind is ExportDateRangeKind.CUSTOM_DATES
            tz = resolve_operator_timezone(
                self.local_timezone,
                require_for_calendar=calendar_bound,
            )
            window = freeze_export_window(
                request.date_spec,
                frozen_at=frozen_at,
                local_tz=tz,
            )
        exports_parent = request.output_root or Path.cwd() / "teams-export"
        final_name = build_export_directory_name(request.user, window)
        staging = prepare_staging_workspace(exports_parent, final_name=final_name)
        progress = TeamsExportProgress()
        store_payload = ExportOutputFormat.CHAT_TRANSCRIPTS in request.output_formats
        jsonl_root = temp_jsonl_dir(staging) if store_payload else staging / "_jsonl_unused"
        chat_pool = BoundedChatSinkPool(jsonl_root=jsonl_root)
        orphan_inv: _OrphanInventory | None = None

        raw_writer: StreamingRawJsonArrayWriter | None = None
        csv_writer: MessagesCsvWriter | None = None
        final_dir: Path | None = None

        try:
            if ExportOutputFormat.RAW_JSON in request.output_formats:
                raw_writer = StreamingRawJsonArrayWriter(staging / RAW_JSON_FILENAME)
            if ExportOutputFormat.MESSAGES_CSV in request.output_formats:
                csv_writer = MessagesCsvWriter(staging / MESSAGES_CSV_FILENAME)

            filter_expr = graph_filter_last_modified_lower(window)
            for page in self.graph.iter_message_pages(
                user_id,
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
                    messages_skipped_missing_timestamp=progress.messages_skipped_missing_timestamp,
                )
                for item in page:
                    progress = TeamsExportProgress(
                        pages_fetched=progress.pages_fetched,
                        messages_read=progress.messages_read + 1,
                        messages_kept=progress.messages_kept,
                        messages_skipped_out_of_range=progress.messages_skipped_out_of_range,
                        messages_skipped_missing_timestamp=progress.messages_skipped_missing_timestamp,
                    )
                    message = normalize_graph_message(item)
                    reason = classify_message_for_window(message, window)
                    if reason is MessageSkipReason.OUT_OF_RANGE:
                        progress = TeamsExportProgress(
                            pages_fetched=progress.pages_fetched,
                            messages_read=progress.messages_read,
                            messages_kept=progress.messages_kept,
                            messages_skipped_out_of_range=progress.messages_skipped_out_of_range
                            + 1,
                            messages_skipped_missing_timestamp=progress.messages_skipped_missing_timestamp,
                        )
                        continue
                    if reason is MessageSkipReason.MISSING_TIMESTAMP:
                        progress = TeamsExportProgress(
                            pages_fetched=progress.pages_fetched,
                            messages_read=progress.messages_read,
                            messages_kept=progress.messages_kept,
                            messages_skipped_out_of_range=progress.messages_skipped_out_of_range,
                            messages_skipped_missing_timestamp=progress.messages_skipped_missing_timestamp
                            + 1,
                        )
                        continue

                    progress = TeamsExportProgress(
                        pages_fetched=progress.pages_fetched,
                        messages_read=progress.messages_read,
                        messages_kept=progress.messages_kept + 1,
                        messages_skipped_out_of_range=progress.messages_skipped_out_of_range,
                        messages_skipped_missing_timestamp=progress.messages_skipped_missing_timestamp,
                    )
                    if raw_writer is not None:
                        raw_writer.write_object(item)
                    if csv_writer is not None:
                        csv_writer.write_message(message)

                    if message.chat_id:
                        if store_payload:
                            chat_pool.write(
                                message.chat_id,
                                item,
                                created=message.created_at,
                                sender_label=message.sender_display,
                            )
                        else:
                            chat_pool.record_metadata(
                                message.chat_id,
                                created=message.created_at,
                                sender_label=message.sender_display,
                            )
                    elif store_payload:
                        orphan_inv = self._write_orphan(orphan_inv, jsonl_root, item)
                    else:
                        orphan_inv = self._count_orphan(orphan_inv, jsonl_root)

                if progress_callback:
                    progress_callback(progress)

            if cancel_check and cancel_check():
                raise TeamsExportCancelledError()

            self._close_primary_writers(raw_writer, csv_writer)
            raw_writer = None
            csv_writer = None

            if store_payload:
                chat_pool.flush_all()
            chat_pool.close_all()
            if orphan_inv is not None:
                if orphan_inv.writer is not None:
                    orphan_inv.writer.flush()
                orphan_inv.close()

            if phase_callback is not None:
                phase_callback("generating_archive")
            self._finalize_outputs(
                staging,
                request=request,
                window=window,
                progress=progress,
                chat_pool=chat_pool,
                orphan_inv=orphan_inv,
                store_payload=store_payload,
                cancel_check=cancel_check,
            )

            if store_payload:
                remove_temp_jsonl(staging)
                assert not (staging / "_jsonl").exists()

            if cancel_check and cancel_check():
                raise TeamsExportCancelledError()
            if pre_publish_check is not None:
                pre_publish_check()
            self._validate_request(request)

            final_dir = finalize_staging_dir(
                staging, exports_parent, final_name=final_name
            )
            return TeamsExportResult(
                status=TeamsExportStatus.COMPLETE,
                staging_dir=None,
                final_dir=final_dir,
                window=window,
                progress=progress,
                chat_count=len(chat_pool.inventory()),
                orphan_count=orphan_inv.message_count if orphan_inv else 0,
            )
        except TeamsExportCancelledError as error:
            self._safe_close_writers(raw_writer, csv_writer, chat_pool, orphan_inv)
            mark_staging_cancelled(staging)
            remove_temp_jsonl(staging)
            cleanup = destroy_staging_dir(staging)
            try:
                raise_if_staging_residual(cleanup, prior_error=error)
            except TeamsExportError as staging_error:
                return TeamsExportResult(
                    status=TeamsExportStatus.CANCELLED,
                    staging_dir=Path(cleanup.residual_paths[0]).parent
                    if cleanup.residual_paths
                    else None,
                    final_dir=None,
                    window=window,
                    progress=progress,
                    message=staging_error.message,
                )
            return TeamsExportResult(
                status=TeamsExportStatus.CANCELLED,
                staging_dir=None,
                final_dir=None,
                window=window,
                progress=progress,
                message=error.message,
            )
        except Exception as error:
            self._safe_close_writers(raw_writer, csv_writer, chat_pool, orphan_inv)
            mark_staging_failed(staging)
            remove_temp_jsonl(staging)
            cleanup = destroy_staging_dir(staging)
            try:
                raise_if_staging_residual(cleanup, prior_error=error)
            except TeamsExportError as staging_error:
                if isinstance(error, TeamsExportError):
                    reason = f"{error.message} {staging_error.message}"
                else:
                    reason = staging_error.message
                return TeamsExportResult(
                    status=TeamsExportStatus.FAILED,
                    staging_dir=Path(cleanup.residual_paths[0]).parent
                    if cleanup.residual_paths
                    else None,
                    final_dir=None,
                    window=window,
                    progress=progress,
                    message=reason,
                )
            if isinstance(error, TeamsExportError):
                reason = error.message
            else:
                reason = type(error).__name__
            _logger.warning("Teams export failed: %s", type(error).__name__)
            status = TeamsExportStatus.FAILED
            if progress.messages_kept > 0:
                status = TeamsExportStatus.PARTIAL
            return TeamsExportResult(
                status=status,
                staging_dir=None,
                final_dir=None,
                window=window,
                progress=progress,
                message=reason,
            )

    def _validate_request(self, request: TeamsExportRequest) -> None:
        if not request.output_formats:
            raise TeamsExportError(
                "At least one export output format must be selected.",
                code="no_formats",
            )
        auth = request.authorization
        if not auth.authorized:
            raise TeamsExportNotAuthorizedError()
        if auth.tenant_id.strip().casefold() != request.user.tenant_id.strip().casefold():
            raise TeamsExportTenantMismatchError()
        validate_entra_object_id(request.user.object_id)

    def _write_orphan(
        self,
        orphan: _OrphanInventory | None,
        jsonl_root: Path,
        item: dict[str, object],
    ) -> _OrphanInventory:
        if orphan is None:
            path = resolve_under_root(jsonl_root, "orphans.jsonl")
            orphan = _OrphanInventory(jsonl_path=path, writer=ChatJsonlWriter(path))
        assert orphan.writer is not None
        orphan.writer.write(item)
        orphan.message_count += 1
        return orphan

    def _count_orphan(self, orphan: _OrphanInventory | None, jsonl_root: Path) -> _OrphanInventory:
        if orphan is None:
            path = resolve_under_root(jsonl_root, "orphans.jsonl")
            orphan = _OrphanInventory(jsonl_path=path)
        orphan.message_count += 1
        return orphan

    def _close_primary_writers(
        self,
        raw_writer: StreamingRawJsonArrayWriter | None,
        csv_writer: MessagesCsvWriter | None,
    ) -> None:
        errors: list[Exception] = []
        for writer, close in (
            (raw_writer, lambda w: w.close()),
            (csv_writer, lambda w: w.close()),
        ):
            if writer is None:
                continue
            try:
                close(writer)
            except Exception as error:
                errors.append(error)
        if errors:
            raise TeamsExportError(
                "Export output could not be finalized.",
                code="writer_close_failed",
            )

    def _safe_close_writers(
        self,
        raw_writer: StreamingRawJsonArrayWriter | None,
        csv_writer: MessagesCsvWriter | None,
        chat_pool: BoundedChatSinkPool,
        orphan: _OrphanInventory | None,
    ) -> None:
        for writer in (raw_writer, csv_writer):
            if writer is None:
                continue
            try:
                writer.close()
            except Exception:
                pass
        try:
            chat_pool.close_all()
        except Exception:
            pass
        if orphan is not None:
            try:
                orphan.close()
            except Exception:
                pass

    def _finalize_outputs(
        self,
        staging: Path,
        *,
        request: TeamsExportRequest,
        window: FrozenExportWindow,
        progress: TeamsExportProgress,
        chat_pool: BoundedChatSinkPool,
        orphan_inv: _OrphanInventory | None,
        store_payload: bool,
        cancel_check: Callable[[], bool] | None,
    ) -> None:
        formats = request.output_formats
        inventory = chat_pool.inventory()
        chat_rows: list[tuple[str, str, int, str]] = []
        chats_dir = resolve_under_root(staging, CHATS_SUBDIR)

        if ExportOutputFormat.CHAT_TRANSCRIPTS in formats:
            for chat_id, item in sorted(inventory.items()):
                if cancel_check and cancel_check():
                    raise TeamsExportCancelledError()
                filename = safe_chat_transcript_filename(chat_id)
                transcript = resolve_under_root(chats_dir, filename)
                if store_payload and item.jsonl_path.is_file():
                    write_chat_transcript_from_jsonl(
                        transcript,
                        item.jsonl_path,
                        title=f"Chat {chat_id}",
                        cancel_check=cancel_check,
                    )
                rel = f"{CHATS_SUBDIR}/{filename}"
                senders = "; ".join(sorted(item.observed_senders))
                chat_rows.append((chat_id, rel, item.message_count, senders))
        else:
            for chat_id, item in sorted(inventory.items()):
                senders = "; ".join(sorted(item.observed_senders))
                chat_rows.append((chat_id, "", item.message_count, senders))

        orphan_rel: str | None = None
        if orphan_inv and orphan_inv.message_count > 0:
            if ExportOutputFormat.CHAT_TRANSCRIPTS in formats and store_payload:
                if cancel_check and cancel_check():
                    raise TeamsExportCancelledError()
                orphans_dir = resolve_under_root(staging, ORPHANS_SUBDIR)
                transcript = resolve_under_root(orphans_dir, ORPHAN_TRANSCRIPT_FILENAME)
                if orphan_inv.jsonl_path.is_file():
                    write_chat_transcript_from_jsonl(
                        transcript,
                        orphan_inv.jsonl_path,
                        title="Messages without chatId",
                        cancel_check=cancel_check,
                    )
                orphan_rel = f"{ORPHANS_SUBDIR}/{ORPHAN_TRANSCRIPT_FILENAME}"

        if ExportOutputFormat.CHAT_INDEX_CSV in formats:
            index_csv = ChatIndexCsvWriter(staging / CHAT_INDEX_CSV_FILENAME)
            for chat_id, rel, count, senders in chat_rows:
                inv = inventory[chat_id]
                index_csv.write_row(
                    chat_id=chat_id,
                    message_count=count,
                    transcript_file=rel,
                    first_created=_iso(inv.first_created),
                    last_created=_iso(inv.last_created),
                    observed_senders=senders,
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
                chat_count=len(inventory),
                orphan_count=orphan_inv.message_count if orphan_inv else 0,
                formats=frozenset(f.value for f in formats),
            )


def _iso(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()