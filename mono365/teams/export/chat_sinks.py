"""Bounded per-chat JSONL sinks (temporary staging)."""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from mono365.teams.export.constants import MAX_MESSAGES_PER_CONVERSATION, MAX_OPEN_CHAT_JSONL
from mono365.teams.export.errors import TeamsExportError
from mono365.teams.export.writers.json_writer import ChatJsonlWriter


@dataclass
class ChatInventory:
    chat_id: str
    jsonl_path: Path
    message_count: int = 0
    first_created: datetime | None = None
    last_created: datetime | None = None
    observed_senders: set[str] = field(default_factory=set)


class BoundedChatSinkPool:
    def __init__(self, *, jsonl_root: Path, max_open: int = MAX_OPEN_CHAT_JSONL) -> None:
        self._jsonl_root = jsonl_root
        self._max_open = max(1, max_open)
        self._inventory: dict[str, ChatInventory] = {}
        self._open: OrderedDict[str, ChatJsonlWriter] = OrderedDict()

    def inventory(self) -> dict[str, ChatInventory]:
        return dict(self._inventory)

    def record_metadata(
        self,
        chat_id: str,
        *,
        created: datetime | None,
        sender_label: str,
    ) -> None:
        item = self._inventory.get(chat_id)
        if item is None:
            path = self._jsonl_root / f"{_file_key(chat_id)}.jsonl"
            item = ChatInventory(chat_id=chat_id, jsonl_path=path)
            self._inventory[chat_id] = item
        item.message_count += 1
        if sender_label:
            item.observed_senders.add(sender_label)
        if created is None:
            return
        if item.first_created is None or created < item.first_created:
            item.first_created = created
        if item.last_created is None or created > item.last_created:
            item.last_created = created

    def write(
        self,
        chat_id: str,
        payload: dict[str, object],
        *,
        created: datetime | None,
        sender_label: str,
    ) -> None:
        item = self._inventory.get(chat_id)
        if item is None:
            path = self._jsonl_root / f"{_file_key(chat_id)}.jsonl"
            item = ChatInventory(chat_id=chat_id, jsonl_path=path)
            self._inventory[chat_id] = item
        if item.message_count >= MAX_MESSAGES_PER_CONVERSATION:
            raise TeamsExportError(
                "Conversation exceeded the per-chat message safety limit.",
                code="conversation_limit",
            )
        writer = self._open.get(chat_id)
        if writer is None:
            writer = ChatJsonlWriter(item.jsonl_path)
            self._open[chat_id] = writer
            self._evict_if_needed()
        else:
            self._open.move_to_end(chat_id)
        writer.write(payload)
        item.message_count += 1
        if sender_label:
            item.observed_senders.add(sender_label)
        if created is None:
            return
        if item.first_created is None or created < item.first_created:
            item.first_created = created
        if item.last_created is None or created > item.last_created:
            item.last_created = created

    def flush_all(self) -> None:
        for writer in self._open.values():
            writer.flush()

    def close_all(self) -> None:
        for writer in self._open.values():
            writer.close()
        self._open.clear()

    def _evict_if_needed(self) -> None:
        while len(self._open) > self._max_open:
            chat_id, writer = self._open.popitem(last=False)
            writer.flush()
            writer.close()


def _file_key(chat_id: str) -> str:
    return hashlib.sha256(chat_id.encode("utf-8")).hexdigest()