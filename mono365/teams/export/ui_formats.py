"""Map simple export UI toggles to backend output formats."""

from __future__ import annotations

from mono365.teams.export.models import ExportOutputFormat


def backend_formats_from_ui(
    *,
    include_html: bool,
    include_csv: bool,
    include_json: bool,
) -> frozenset[ExportOutputFormat]:
    if not any((include_html, include_csv, include_json)):
        raise ValueError("Select at least one message output format.")
    formats: set[ExportOutputFormat] = {ExportOutputFormat.SUMMARY_JSON}
    if include_html:
        formats.update(
            {
                ExportOutputFormat.INDEX_HTML,
                ExportOutputFormat.CHAT_TRANSCRIPTS,
                ExportOutputFormat.CHAT_INDEX_CSV,
            }
        )
    if include_csv:
        formats.add(ExportOutputFormat.MESSAGES_CSV)
        formats.add(ExportOutputFormat.CHAT_INDEX_CSV)
    if include_json:
        formats.add(ExportOutputFormat.RAW_JSON)
    return frozenset(formats)