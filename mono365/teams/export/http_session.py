"""Dedicated requests sessions for Teams Chat Export Graph calls."""

from __future__ import annotations

from typing import Any

import requests

from mono365.core.tls import configure_native_tls_trust

# (connect, read) seconds — aligned with TeamsExportGraphClient defaults
DEFAULT_GRAPH_TIMEOUT = (5.0, 120.0)


class TeamsExportGraphHttpSession(requests.Session):
    """Graph HTTP transport with native TLS verification and redirects disabled."""

    def __init__(self, *, timeout: tuple[float, float] = DEFAULT_GRAPH_TIMEOUT) -> None:
        super().__init__()
        self._default_timeout = timeout

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        kwargs.setdefault("allow_redirects", False)
        if "timeout" not in kwargs:
            kwargs["timeout"] = self._default_timeout
        return super().request(method, url, **kwargs)


def create_teams_export_graph_http_session(
    *,
    timeout: tuple[float, float] = DEFAULT_GRAPH_TIMEOUT,
) -> TeamsExportGraphHttpSession:
    configure_native_tls_trust()
    return TeamsExportGraphHttpSession(timeout=timeout)