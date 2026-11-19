"""Shared constants for Teams chat export."""

from __future__ import annotations

GRAPH_HOST = "graph.microsoft.com"
GRAPH_V1_BASE = "https://graph.microsoft.com/v1.0"
GET_ALL_MESSAGES_MAX_TOP = 50
DEFAULT_ROLLING_DAYS = 30
ROLLING_DAY_PRESETS = (7, 15, 30, 90, 180, 365)
# Safety margin on Graph lastModifiedDateTime lower bound (clock skew / indexing).
MODIFIED_LOWER_BOUND_SLACK = __import__("datetime").timedelta(hours=24)
MAX_GRAPH_RETRIES = 5
MAX_RETRY_WAIT_SECONDS = 30.0
RETRY_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_OPEN_CHAT_JSONL = 32
# Per-conversation safety bound (messages retained in a single chat sink).
MAX_MESSAGES_PER_CONVERSATION = 2_000_000
LARGE_CONVERSATION_MEMORY_NOTE = (
    "Very large individual conversations can require substantial memory while "
    "transcripts are generated because message bodies are accumulated in memory "
    f"up to {MAX_MESSAGES_PER_CONVERSATION:,} messages per chat."
)
TEMP_JSONL_SUBDIR = "_jsonl"
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

EXPORT_DISCLAIMER = (
    "This export is a point-in-time extract from Microsoft Graph. "
    "It is not guaranteed to be complete, tamper-evident, or suitable "
    "as a legal or compliance archive."
)

RAW_JSON_FILENAME = "messages.raw.json"
MESSAGES_CSV_FILENAME = "messages.csv"
CHAT_INDEX_CSV_FILENAME = "chat-index.csv"
INDEX_HTML_FILENAME = "index.html"
SUMMARY_JSON_FILENAME = "summary.json"
CHATS_SUBDIR = "chats"
ORPHANS_SUBDIR = "orphans"
ORPHAN_TRANSCRIPT_FILENAME = "messages-without-chat.html"