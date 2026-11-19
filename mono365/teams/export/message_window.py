"""Created-date inclusion rules for export windows."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from mono365.teams.export.date_range import message_created_in_window
from mono365.teams.export.models import FrozenExportWindow


class MessageSkipReason(str, Enum):
    KEEP = "keep"
    OUT_OF_RANGE = "out_of_range"
    MISSING_TIMESTAMP = "missing_timestamp"


def classify_created_for_window(
    created_at: datetime | None,
    window: FrozenExportWindow,
) -> MessageSkipReason:
    if created_at is None:
        if window.created_start_utc is None and window.created_end_exclusive_utc is None:
            return MessageSkipReason.KEEP
        return MessageSkipReason.MISSING_TIMESTAMP
    if message_created_in_window(created_at, window):
        return MessageSkipReason.KEEP
    return MessageSkipReason.OUT_OF_RANGE


def classify_message_for_window(message: object, window: FrozenExportWindow) -> MessageSkipReason:
    created_at = getattr(message, "created_at", None)
    return classify_created_for_window(created_at, window)


def should_keep_message(message: object, window: FrozenExportWindow) -> bool:
    return classify_message_for_window(message, window) is MessageSkipReason.KEEP