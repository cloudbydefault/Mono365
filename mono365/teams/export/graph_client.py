"""Microsoft Graph getAllMessages client with bounded retries."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

from mono365.teams.export.constants import (
    GET_ALL_MESSAGES_MAX_TOP,
    GRAPH_V1_BASE,
    MAX_GRAPH_RETRIES,
    MAX_RETRY_WAIT_SECONDS,
    RETRY_HTTP_STATUSES,
)
from mono365.teams.export.errors import TeamsExportCancelledError, TeamsExportGraphError
from mono365.teams.export.identity import validate_entra_object_id
from mono365.teams.export.pagination import (
    initial_get_all_messages_url,
    validate_get_all_messages_next_link,
)
from mono365.teams.export.retry import sleep_with_cancel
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
        max_retry_wait: float = MAX_RETRY_WAIT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        page_top: int = GET_ALL_MESSAGES_MAX_TOP,
        pre_request_check: Callable[[], None] | None = None,
    ) -> None:
        self._tokens = token_provider
        self._http = http
        self._timeout = timeout
        self._max_retries = max_retries
        self._max_retry_wait = max_retry_wait
        self._sleep = sleep
        self._page_top = min(max(1, page_top), GET_ALL_MESSAGES_MAX_TOP)
        self._retry_wait_spent = 0.0
        self._pre_request_check = pre_request_check

    def iter_message_pages(
        self,
        user_id: str,
        *,
        filter_expr: str | None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Iterator[tuple[dict[str, Any], ...]]:
        if self._http is None:
            raise TeamsExportGraphError("HTTP session is required.")

        subject = validate_entra_object_id(user_id)
        url = initial_get_all_messages_url(
            subject,
            filter_expr=filter_expr,
            top=self._page_top,
        )
        visited: set[str] = set()
        while url:
            if cancel_check and cancel_check():
                raise TeamsExportCancelledError()
            if url in visited:
                raise TeamsExportGraphError(
                    "Graph pagination repeated the same continuation link.",
                    code="repeated_next_link",
                )
            visited.add(url)
            payload = self._get_json(url, cancel_check=cancel_check)
            page = self._parse_page(payload)
            yield page
            if "@odata.nextLink" not in payload:
                break
            next_link = payload["@odata.nextLink"]
            if not isinstance(next_link, str) or not next_link.strip():
                raise TeamsExportGraphError(
                    "Graph returned a malformed pagination link.",
                    code="malformed_next_link",
                )
            try:
                url = validate_get_all_messages_next_link(
                    next_link.strip(),
                    expected_user_id=subject,
                )
            except ValueError as error:
                raise TeamsExportGraphError(
                    "Graph returned an untrusted pagination link.",
                    code="invalid_next_link",
                ) from error

    def _parse_page(self, payload: dict[str, Any]) -> tuple[dict[str, Any], ...]:
        if "value" not in payload:
            raise TeamsExportGraphError(
                "Graph response is missing a value collection.",
                code="malformed_response",
            )
        values = payload["value"]
        if not isinstance(values, list):
            raise TeamsExportGraphError(
                "Graph response value collection is invalid.",
                code="malformed_response",
            )
        items: list[dict[str, Any]] = []
        for index, item in enumerate(values):
            if not isinstance(item, dict):
                raise TeamsExportGraphError(
                    f"Graph returned an invalid message entry at index {index}.",
                    code="malformed_response",
                )
            items.append(item)
        return tuple(items)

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
        if self._pre_request_check is not None:
            self._pre_request_check()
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
                    allow_redirects=False,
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

            if status in {301, 302, 303, 307, 308}:
                raise TeamsExportGraphError(
                    "Graph attempted an HTTP redirect.",
                    code="redirect_refused",
                )

            if status == 401 and not refreshed:
                if self._pre_request_check is not None:
                    self._pre_request_check()
                token = self._tokens.acquire_token(force_refresh=True)
                refreshed = True
                continue

            headers_map = getattr(response, "headers", None) or {}
            retry_after = _parse_retry_after(headers_map.get("Retry-After"))
            if status in RETRY_HTTP_STATUSES and retries < self._max_retries:
                retries += 1
                requested = retry_after if retry_after is not None else float(retries)
                if requested > self._max_retry_wait - self._retry_wait_spent:
                    raise TeamsExportGraphError(
                        "Graph throttling exceeded the allowed retry wait.",
                        code="retry_budget_exceeded",
                    )
                budget = self._max_retry_wait - self._retry_wait_spent
                slept = sleep_with_cancel(
                    requested,
                    budget_remaining=budget,
                    cancel_check=cancel_check,
                    sleep=self._sleep,
                )
                self._retry_wait_spent += slept
                continue

            raise TeamsExportGraphError(
                "Graph request failed.",
                code="http_error",
            )