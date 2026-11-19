"""CSV export writers."""

from __future__ import annotations

import csv
from pathlib import Path

from mono365.ui.csv_safe import csv_formula_safe_cell
from mono365.teams.export.normalize import (
    NormalizedChatMessage,
    attachments_summary,
    reactions_summary,
)

_OBSERVED_SENDERS_MEMBERSHIP_NOTE = (
    "Observed senders are names seen on exported messages; not a chat membership roster."
)


class MessagesCsvWriter:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._file = path.open("w", encoding="utf-8", newline="")
        self._writer = csv.writer(self._file)
        self._writer.writerow(
            [
                "messageId",
                "chatId",
                "createdDateTime",
                "lastModifiedDateTime",
                "deletedDateTime",
                "messageType",
                "senderDisplay",
                "senderId",
                "senderKind",
                "teamId",
                "channelId",
                "bodyContentType",
                "bodyText",
                "attachments",
                "reactions",
            ]
        )
        self.count = 0

    def write_message(self, message: NormalizedChatMessage) -> None:
        team_id = ""
        channel_id = ""
        if message.channel_identity is not None:
            team_id = message.channel_identity.team_id or ""
            channel_id = message.channel_identity.channel_id or ""
        self._writer.writerow(
            [
                csv_formula_safe_cell(message.graph_id),
                csv_formula_safe_cell(message.chat_id or ""),
                csv_formula_safe_cell(
                    message.created_at.isoformat() if message.created_at else ""
                ),
                csv_formula_safe_cell(
                    message.last_modified_at.isoformat()
                    if message.last_modified_at
                    else ""
                ),
                csv_formula_safe_cell(
                    message.deleted_at.isoformat() if message.deleted_at else ""
                ),
                csv_formula_safe_cell(message.message_type or ""),
                csv_formula_safe_cell(message.sender_display),
                csv_formula_safe_cell(message.sender_id or ""),
                csv_formula_safe_cell(message.sender_kind),
                csv_formula_safe_cell(team_id),
                csv_formula_safe_cell(channel_id),
                csv_formula_safe_cell(message.body_content_type or ""),
                csv_formula_safe_cell(message.body_plaintext),
                csv_formula_safe_cell(attachments_summary(message.attachments)),
                csv_formula_safe_cell(reactions_summary(message.reactions)),
            ]
        )
        self.count += 1

    def flush(self) -> None:
        self._file.flush()

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()


class ChatIndexCsvWriter:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._file = path.open("w", encoding="utf-8", newline="")
        self._writer = csv.writer(self._file)
        self._writer.writerow(
            [
                "chatId",
                "messageCount",
                "transcriptFile",
                "firstCreated",
                "lastCreated",
                "observedSenders",
                "membershipNote",
            ]
        )

    def write_row(
        self,
        *,
        chat_id: str,
        message_count: int,
        transcript_file: str,
        first_created: str,
        last_created: str,
        observed_senders: str,
    ) -> None:
        self._writer.writerow(
            [
                csv_formula_safe_cell(chat_id),
                message_count,
                csv_formula_safe_cell(transcript_file),
                csv_formula_safe_cell(first_created),
                csv_formula_safe_cell(last_created),
                csv_formula_safe_cell(observed_senders),
                csv_formula_safe_cell(_OBSERVED_SENDERS_MEMBERSHIP_NOTE),
            ]
        )

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()