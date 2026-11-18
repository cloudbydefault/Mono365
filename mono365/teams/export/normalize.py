"""Graph chat message normalization."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from mono365.teams.export.date_range import message_created_in_window
from mono365.teams.export.models import FrozenExportWindow


@dataclass(frozen=True, slots=True)
class NormalizedAttachmentMeta:
    attachment_id: str | None
    name: str | None
    content_type: str | None
    content_url: str | None


@dataclass(frozen=True, slots=True)
class NormalizedReactionMeta:
    reaction_type: str | None
    user_id: str | None
    created_at: datetime | None


@dataclass(frozen=True, slots=True)
class NormalizedChatMessage:
    graph_id: str
    chat_id: str | None
    created_at: datetime | None
    last_modified_at: datetime | None
    message_type: str | None
    from_display_name: str | None
    from_user_id: str | None
    body_content: str | None
    body_content_type: str | None
    attachments: tuple[NormalizedAttachmentMeta, ...]
    reactions: tuple[NormalizedReactionMeta, ...]
    raw: dict[str, Any]


def parse_graph_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def normalize_graph_message(payload: dict[str, Any]) -> NormalizedChatMessage:
    body = payload.get("body") if isinstance(payload.get("body"), dict) else {}
    from_block = payload.get("from") if isinstance(payload.get("from"), dict) else {}
    user = from_block.get("user") if isinstance(from_block.get("user"), dict) else {}
    chat = payload.get("chatId")
    chat_id = str(chat) if chat else None

    attachments: list[NormalizedAttachmentMeta] = []
    raw_attachments = payload.get("attachments")
    if isinstance(raw_attachments, list):
        for item in raw_attachments:
            if not isinstance(item, dict):
                continue
            attachments.append(
                NormalizedAttachmentMeta(
                    attachment_id=_str_or_none(item.get("id")),
                    name=_str_or_none(item.get("name")),
                    content_type=_str_or_none(item.get("contentType")),
                    content_url=_str_or_none(item.get("contentUrl")),
                )
            )

    reactions: list[NormalizedReactionMeta] = []
    raw_reactions = payload.get("reactions")
    if isinstance(raw_reactions, list):
        for item in raw_reactions:
            if not isinstance(item, dict):
                continue
            user_block = item.get("user") if isinstance(item.get("user"), dict) else {}
            reactions.append(
                NormalizedReactionMeta(
                    reaction_type=_str_or_none(item.get("reactionType")),
                    user_id=_str_or_none(user_block.get("id")),
                    created_at=parse_graph_datetime(_str_or_none(item.get("createdDateTime"))),
                )
            )

    return NormalizedChatMessage(
        graph_id=str(payload.get("id") or ""),
        chat_id=chat_id,
        created_at=parse_graph_datetime(_str_or_none(payload.get("createdDateTime"))),
        last_modified_at=parse_graph_datetime(_str_or_none(payload.get("lastModifiedDateTime"))),
        message_type=_str_or_none(payload.get("messageType")),
        from_display_name=_str_or_none(user.get("displayName")),
        from_user_id=_str_or_none(user.get("id")),
        body_content=_str_or_none(body.get("content")),
        body_content_type=_str_or_none(body.get("contentType")),
        attachments=tuple(attachments),
        reactions=tuple(reactions),
        raw=payload,
    )


def message_in_export_window(
    message: NormalizedChatMessage,
    window: FrozenExportWindow,
) -> bool:
    return message_created_in_window(message.created_at, window)


def attachments_summary(attachments: tuple[NormalizedAttachmentMeta, ...]) -> str:
    if not attachments:
        return ""
    parts = []
    for item in attachments:
        label = item.name or item.content_type or item.attachment_id or "attachment"
        parts.append(label)
    return "; ".join(parts)


def reactions_summary(reactions: tuple[NormalizedReactionMeta, ...]) -> str:
    if not reactions:
        return ""
    parts = []
    for item in reactions:
        kind = item.reaction_type or "reaction"
        parts.append(kind)
    return "; ".join(parts)


def raw_json_line(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _str_or_none(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None