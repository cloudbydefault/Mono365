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
    if parsed.hostname != GRAPH_HOST:
        raise ValueError("nextLink host is not trusted.")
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
) -> tuple[tuple[dict[str, object], ...], bool]:
    """Return collected rows and whether pagination completed within the page limit."""
    safe_path = "/" + path.lstrip("/")
    items: list[dict[str, object]] = []
    pages = 0
    while True:
        pages += 1
        if pages > max_pages:
            return tuple(items), False
        payload = client.get(safe_path, capability=capability)
        values = payload.get("value")
        if isinstance(values, list):
            for entry in values:
                if isinstance(entry, dict):
                    items.append(entry)
        next_link = payload.get("@odata.nextLink")
        if not isinstance(next_link, str) or not next_link:
            return tuple(items), True
        safe_path = graph_path_from_next_link(next_link)
