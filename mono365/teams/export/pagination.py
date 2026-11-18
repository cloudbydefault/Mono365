"""Safe Graph pagination helpers for Teams export."""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlparse

from mono365.teams.export.constants import GRAPH_HOST, GRAPH_V1_BASE
from mono365.teams.export.identity import validate_entra_object_id

_GET_ALL_MESSAGES_PATH = re.compile(
    r"^/users/([^/]+)/chats/getAllMessages/?$",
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
    if "%" in suffix:
        decoded = unquote(suffix)
        if decoded != suffix and ".." in decoded:
            raise ValueError("nextLink must not use encoded path traversal.")
    if _contains_path_traversal(suffix):
        raise ValueError("nextLink must not traverse paths.")
    if parsed.query:
        suffix = f"{suffix}?{parsed.query}"
    return suffix


def validate_get_all_messages_next_link(
    next_link: str,
    *,
    expected_user_id: str,
) -> str:
    """Return absolute Graph URL only when continuation targets the same user."""

    expected = validate_entra_object_id(expected_user_id)
    path_and_query = graph_path_from_next_link(next_link)
    path_only = path_and_query.split("?", 1)[0]
    match = _GET_ALL_MESSAGES_PATH.match(path_only)
    if not match:
        raise ValueError("nextLink is not a getAllMessages continuation.")
    raw_user = unquote(match.group(1))
    if raw_user.casefold() != expected.casefold():
        raise ValueError("nextLink targets a different user than the export subject.")
    try:
        validate_entra_object_id(raw_user)
    except Exception as error:
        raise ValueError("nextLink embeds an invalid user id.") from error
    return f"{GRAPH_V1_BASE}{path_and_query}"


def initial_get_all_messages_url(user_id: str, *, filter_expr: str | None, top: int) -> str:
    normalized = validate_entra_object_id(user_id)
    base = f"{GRAPH_V1_BASE}/users/{normalized}/chats/getAllMessages"
    params: list[str] = [f"$top={int(top)}"]
    if filter_expr:
        params.append(f"$filter={quote(filter_expr, safe='')}")
    return f"{base}?{'&'.join(params)}"


def _contains_path_traversal(path: str) -> bool:
    parts = [unquote(segment) for segment in path.split("/")]
    return any(part in {".", ".."} for part in parts)