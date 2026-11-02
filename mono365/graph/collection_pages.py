"""Bounded Graph collection pagination for live discovery."""

from __future__ import annotations

from urllib.parse import urlparse

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient

GRAPH_HOST = "graph.microsoft.com"
MAX_COLLECTION_PAGES = 50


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


def fetch_collection_pages(
    client: GraphClient,
    path: str,
    *,
    capability: GraphCapability,
    max_pages: int = MAX_COLLECTION_PAGES,
    consistency_level_eventual: bool = False,
    strict_collection: bool = False,
) -> tuple[tuple[dict[str, object], ...], bool]:
    """Return collected rows and whether pagination completed within the page limit."""
    safe_path = "/" + path.lstrip("/")
    items: list[dict[str, object]] = []
    visited_paths: set[str] = {safe_path}
    pages = 0
    while True:
        pages += 1
        if pages > max_pages:
            return tuple(items), False
        payload = client.get(
            safe_path,
            capability=capability,
            consistency_level_eventual=consistency_level_eventual,
        )
        if strict_collection:
            if not isinstance(payload, dict):
                return tuple(items), False
            if "value" not in payload:
                return tuple(items), False
            values = payload["value"]
            if not isinstance(values, list):
                return tuple(items), False
            for entry in values:
                if not isinstance(entry, dict):
                    return tuple(items), False
                items.append(entry)
            try:
                next_path = _strict_collection_next_path(payload)
            except _StrictPaginationError:
                return tuple(items), False
            if next_path is None:
                return tuple(items), True
            if next_path in visited_paths:
                return tuple(items), False
            visited_paths.add(next_path)
            safe_path = next_path
            continue
        values = payload.get("value") if isinstance(payload, dict) else None
        if isinstance(values, list):
            for entry in values:
                if isinstance(entry, dict):
                    items.append(entry)
        next_link = payload.get("@odata.nextLink") if isinstance(payload, dict) else None
        if not isinstance(next_link, str) or not next_link:
            return tuple(items), True
        try:
            safe_path = graph_path_from_next_link(next_link)
        except ValueError:
            return tuple(items), False


def _strict_collection_next_path(payload: dict[str, object]) -> str | None:
    """Return the next Graph path, or None when pagination is complete."""

    if "@odata.nextLink" not in payload:
        return None
    raw = payload["@odata.nextLink"]
    if not isinstance(raw, str) or not raw.strip():
        raise _StrictPaginationError()
    try:
        return graph_path_from_next_link(raw.strip())
    except ValueError as error:
        raise _StrictPaginationError() from error


class _StrictPaginationError(Exception):
    """Strict collection pagination could not continue safely."""

