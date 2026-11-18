"""HTML transcript and index writers."""

from __future__ import annotations

import html
import json
from pathlib import Path

from mono365.teams.export.constants import EXPORT_DISCLAIMER
from mono365.teams.export.models import FrozenExportWindow, VerifiedExportUser
from mono365.teams.export.normalize import (
    NormalizedChatMessage,
    attachments_summary,
    normalize_graph_message,
    reactions_summary,
)


def escape_html_text(value: str) -> str:
    return html.escape(value, quote=True)


def render_message_html(message: NormalizedChatMessage) -> str:
    created = message.created_at.isoformat() if message.created_at else "—"
    sender = escape_html_text(message.from_display_name or message.from_user_id or "—")
    body = message.body_content or ""
    if (message.body_content_type or "").lower() == "html":
        body_escaped = escape_html_text(body)
    else:
        body_escaped = escape_html_text(body).replace("\n", "<br>")
    attach = escape_html_text(attachments_summary(message.attachments))
    react = escape_html_text(reactions_summary(message.reactions))
    parts = [
        f'<article class="message"><header><time>{escape_html_text(created)}</time> ',
        f'<span class="sender">{sender}</span></header>',
        f'<div class="body">{body_escaped}</div>',
    ]
    if attach:
        parts.append(f'<div class="meta">Attachments: {attach}</div>')
    if react:
        parts.append(f'<div class="meta">Reactions: {react}</div>')
    parts.append("</article>")
    return "".join(parts)


def write_chat_transcript(
    path: Path,
    *,
    title: str,
    messages: list[NormalizedChatMessage],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    chunks = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>{escape_html_text(title)}</title>",
        "<style>body{font-family:system-ui,sans-serif;margin:1rem;} .message{border-bottom:1px solid #ccc;padding:.5rem 0;} .meta{color:#555;font-size:.9rem;}</style>",
        "</head><body>",
        f"<h1>{escape_html_text(title)}</h1>",
        f"<p class='disclaimer'>{escape_html_text(EXPORT_DISCLAIMER)}</p>",
    ]
    for message in messages:
        chunks.append(render_message_html(message))
    chunks.append("</body></html>")
    path.write_text("".join(chunks), encoding="utf-8")


def write_chat_transcript_from_jsonl(path: Path, jsonl_path: Path, *, title: str) -> int:
    messages: list[NormalizedChatMessage] = []
    with jsonl_path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                messages.append(normalize_graph_message(payload))
    messages.sort(key=lambda m: m.created_at or _min_dt())
    write_chat_transcript(path, title=title, messages=messages)
    return len(messages)


def write_index_html(
    path: Path,
    *,
    user: VerifiedExportUser,
    window: FrozenExportWindow,
    chat_rows: list[tuple[str, str, int]],
    orphan_transcript: str | None,
) -> None:
    period = _window_label(window)
    lines = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        "<title>Teams chat export index</title>",
        "<style>body{font-family:system-ui,sans-serif;margin:1rem;} table{border-collapse:collapse;} td,th{border:1px solid #ccc;padding:.4rem .6rem;}</style>",
        "</head><body>",
        "<h1>Teams chat export</h1>",
        f"<p class='disclaimer'>{escape_html_text(EXPORT_DISCLAIMER)}</p>",
        f"<p>User: {escape_html_text(user.user_principal_name)} ({escape_html_text(user.object_id)})</p>",
        f"<p>Tenant: {escape_html_text(user.tenant_id)}</p>",
        f"<p>Period: {escape_html_text(period)}</p>",
        "<table><thead><tr><th>Chat</th><th>Messages</th><th>Transcript</th></tr></thead><tbody>",
    ]
    for chat_id, rel_path, count in chat_rows:
        lines.append(
            "<tr>"
            f"<td>{escape_html_text(chat_id)}</td>"
            f"<td>{count}</td>"
            f"<td><a href='{escape_html_text(rel_path)}'>open</a></td>"
            "</tr>"
        )
    if orphan_transcript:
        lines.append(
            "<tr><td>(no chatId)</td><td>see file</td>"
            f"<td><a href='{escape_html_text(orphan_transcript)}'>open</a></td></tr>"
        )
    lines.append("</tbody></table></body></html>")
    path.write_text("".join(lines), encoding="utf-8")


def _window_label(window: FrozenExportWindow) -> str:
    start = (
        window.created_start_utc.isoformat()
        if window.created_start_utc
        else "beginning"
    )
    end = (
        window.created_end_exclusive_utc.isoformat()
        if window.created_end_exclusive_utc
        else "now"
    )
    return f"createdDateTime >= {start} and < {end} (frozen at {window.frozen_at_utc.isoformat()})"


def _min_dt():
    from datetime import datetime, timezone

    return datetime.min.replace(tzinfo=timezone.utc)