"""Microsoft Graph getAllMessages client with bounded retries."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any, Protocol

from mono365.teams.export.constants import (
    GET_ALL_MESSAGES_MAX_TOP,
    GRAPH_V1_BASE,
    MAX_GRAPH_RETRIES,
    RETRY_HTTP_STATUSES,
)
from mono365.teams.export.errors import TeamsExportCancelledError, TeamsExportGraphError
from mono365.teams.export.pagination import (
    initial_get_all_messages_url,
    validate_get_all_messages_next_link,
)
from mono365.teams.export.tokens import TeamsExportTokenProvider

_logger = logging.getLogger(__name__)


class HttpTeamsExportSession(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


class TeamsExportGraphClient:
    def __init__(
        self,
        token_provider: TeamsExportTokenProvider,
        *,
        http: HttpTeamsExportSession | None = None,
        timeout: tuple[float, float] = (5.0, 120.0),
        max_retries: int = MAX_GRAPH_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
        page_top: int = GET_ALL_MESSAGES_MAX_TOP,
    ) -> None:
        self._tokens = token_provider
        self._http = http
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep = sleep
        self._page_top = min(max(1, page_top), GET_ALL_MESSAGES_MAX_TOP)

    def iter_message_pages(
        self,
        user_id: str,
        *,
        filter_expr: str | None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Iterator[tuple[dict[str, Any], ...]]:
        if self._http is None:
            raise TeamsExportGraphError("HTTP session is required.")

        url = initial_get_all_messages_url(
            user_id,
            filter_expr=filter_expr,
            top=self._page_top,
        )
        while url:
            if cancel_check and cancel_check():
                raise TeamsExportCancelledError()
            payload = self._get_json(url, cancel_check=cancel_check)
            values = payload.get("value")
            if isinstance(values, list):
                page = tuple(item for item in values if isinstance(item, dict))
                if page:
                    yield page
            next_link = payload.get("@odata.nextLink")
            if not isinstance(next_link, str) or not next_link.strip():
                break
            try:
                url = validate_get_all_messages_next_link(next_link.strip())
            except ValueError as error:
                raise TeamsExportGraphError(
                    "Graph returned an untrusted pagination link.",
                    code="invalid_next_link",
                ) from error

    def _get_json(
        self,
        url: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if not url.startswith(GRAPH_V1_BASE):
            raise TeamsExportGraphError(
                "Refusing to call a non-Graph export URL.",
                code="invalid_url",
            )
        retries = 0
        refreshed = False
        token = self._tokens.acquire_token()
        while True:
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if cancel_check and cancel_check():
                raise TeamsExportCancelledError()
            try:
                response = self._http.get(  # type: ignore[union-attr]
                    url,
                    headers=headers,
                    timeout=self._timeout,
                )
            except Exception as error:
                raise TeamsExportGraphError(
                    f"Graph request failed: {type(error).__name__}",
                    code="network_error",
                ) from error

            status = getattr(response, "status_code", None)
            _logger.info(
                "Teams export Graph GET status=%s retry=%s",
                status,
                retries,
            )
            if status is not None and 200 <= status < 300:
                try:
                    body = response.json()
                except (ValueError, json.JSONDecodeError) as error:
                    raise TeamsExportGraphError(
                        "Graph returned invalid JSON.",
                        code="invalid_json",
                    ) from error
                if not isinstance(body, dict):
                    raise TeamsExportGraphError(
                        "Graph returned an unexpected payload.",
                        code="invalid_response",
                    )
                return body

            if status == 401 and not refreshed:
                token = self._tokens.acquire_token(force_refresh=True)
                refreshed = True
                continue

            headers = getattr(response, "headers", None) or {}
            retry_after = _parse_retry_after(headers.get("Retry-After"))
            if status in RETRY_HTTP_STATUSES and retries < self._max_retries:
                retries += 1
                delay = retry_after if retry_after is not None else float(retries)
                self._sleep(delay)
                continue

            text = ""
            if hasattr(response, "text"):
                text = (response.text or "")[:200]
            raise TeamsExportGraphError(
                f"Graph request failed with HTTP {status}. {text}".strip(),
                code="http_error",
            )