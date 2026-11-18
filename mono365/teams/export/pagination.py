"""Safe Graph pagination helpers for Teams export."""

from __future__ import annotations

import re
from urllib.parse import quote, urlparse

from mono365.teams.export.constants import GRAPH_HOST, GRAPH_V1_BASE

_GET_ALL_MESSAGES_PATH = re.compile(
    r"^/users/[^/]+/chats/getAllMessages/?$",
    re.IGNORECASE,
)


def graph_path_from_next_link(next_link: str) -> str:
    parsed = urlparse(next_link)
    if parsed.scheme != "https":
        raise ValueError("nextLink must use HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("nextLink must not include userinfo.")
    if parsed.fragment:
        raise ValueError("nextLink must not include a fragment.")
    if parsed.hostname != GRAPH_HOST:
        raise ValueError("nextLink host is not trusted.")
    port = parsed.port
    if port is not None and port != 443:
        raise ValueError("nextLink must use the default HTTPS port.")
    if not parsed.path.startswith("/v1.0/"):
        raise ValueError("nextLink must target Graph v1.0.")
    suffix = parsed.path[len("/v1.0") :]
    if parsed.query:
        suffix = f"{suffix}?{parsed.query}"
    return suffix


def validate_get_all_messages_next_link(next_link: str) -> str:
    """Return absolute Graph URL only if nextLink is trusted for export pagination."""

    path_only = graph_path_from_next_link(next_link).split("?", 1)[0]
    if not _GET_ALL_MESSAGES_PATH.match(path_only):
        raise ValueError("nextLink is not a getAllMessages continuation.")
    return f"{GRAPH_V1_BASE}{graph_path_from_next_link(next_link)}"


def initial_get_all_messages_url(user_id: str, *, filter_expr: str | None, top: int) -> str:
    user_id = user_id.strip()
    if not user_id or ".." in user_id or "/" in user_id:
        raise ValueError("Invalid user id.")
    base = f"{GRAPH_V1_BASE}/users/{user_id}/chats/getAllMessages"
    params: list[str] = [f"$top={int(top)}"]
    if filter_expr:
        params.append(f"$filter={quote(filter_expr, safe='')}")
    return f"{base}?{'&'.join(params)}"