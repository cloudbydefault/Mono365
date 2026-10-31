"""Delegated Microsoft Graph Teams chat messaging (Checkpoint A)."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote, urlparse

import requests

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import (
    GraphCapability,
    TEAMS_CHECKPOINT_CAPABILITIES,
    scopes_for,
)
from mono365.graph.client import GRAPH_BASE_URL, _error_details, _retry_after, _safe_log_path
from mono365.graph.collection_pages import GRAPH_HOST, graph_path_from_next_link
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.teams.destination import TeamsDestination


MAX_TEAMS_CHAT_LIST_PAGES = 5


@dataclass(frozen=True, slots=True)
class TeamsGraphUser:
    id: str
    display_name: str | None
    user_principal_name: str | None
    user_type: str | None
    external_user_state: str | None


@dataclass(frozen=True, slots=True)
class PaginatedCollectionResult:
    items: tuple[Any, ...]
    complete: bool


def parse_member_page(
    payload: Mapping[str, object],
) -> tuple[tuple[Any, ...], str | None]:
    values = payload.get("value")
    if not isinstance(values, list):
        return (), None
    members: list[Any] = []
    for item in values:
        members.append(item)
    next_link = payload.get("@odata.nextLink")
    if isinstance(next_link, str) and next_link.strip():
        return tuple(members), next_link.strip()
    return tuple(members), None


def parse_chat_page(payload: Mapping[str, object]) -> tuple[tuple[dict[str, Any], ...], str | None]:
    values = payload.get("value")
    if not isinstance(values, list):
        return (), None
    chats: list[dict[str, Any]] = []
    for item in values:
        if isinstance(item, dict):
            chats.append(item)
    next_link = payload.get("@odata.nextLink")
    if isinstance(next_link, str) and next_link.strip():
        return tuple(chats), next_link.strip()
    return tuple(chats), None


CHECKPOINT_A_TEST_MESSAGE = (
    "Mono365 Teams integration test. No credentials included. "
    "Test message from the signed-in operator."
)

_CHAT_ID_PATTERN = re.compile(
    r"^/chats/[^/?#]+/members$",
    re.IGNORECASE,
)
_ALLOWED_NEXT_LINK_PATHS = frozenset({"/me/chats"})


class HttpTeamsSession(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...
    def post(self, url: str, **kwargs: Any) -> Any: ...


@dataclass(frozen=True, slots=True)
class TeamsGraphMessageResult:
    http_status: int
    message_id: str | None
    request_id: str | None


def safe_graph_url_from_next_link(next_link: str) -> str:
    """Validate @odata.nextLink and rebuild a trusted Graph URL (never follow redirects as-is)."""

    suffix = graph_path_from_next_link(next_link)
    base_path = suffix.split("?", 1)[0]
    if base_path.casefold() in {item.casefold() for item in _ALLOWED_NEXT_LINK_PATHS}:
        pass
    elif _CHAT_ID_PATTERN.match(base_path):
        pass
    else:
        raise ValueError("nextLink targets an unexpected Microsoft Graph path.")
    parsed = urlparse(next_link)
    if parsed.scheme != "https":
        raise ValueError("nextLink must use HTTPS.")
    if parsed.hostname != GRAPH_HOST:
        raise ValueError("nextLink host is not trusted.")
    return f"{GRAPH_BASE_URL}{suffix}"


class TeamsGraphClient:
    """Minimal Graph client for Teams chat discovery and test messaging."""

    def __init__(
        self,
        auth: GraphTokenProvider,
        *,
        http: HttpTeamsSession | None = None,
        timeout: tuple[float, float] = (5.0, 30.0),
        sleep: Callable[[float], None] = time.sleep,
        max_member_pages: int = 5,
        max_chat_list_pages: int = MAX_TEAMS_CHAT_LIST_PAGES,
    ) -> None:
        self._auth = auth
        self._http = http or requests.Session()
        self._timeout = timeout
        self._sleep = sleep
        self._max_member_pages = max_member_pages
        self._max_chat_list_pages = max_chat_list_pages
        self._logger = logging.getLogger(__name__)

    def get_me_profile(self) -> dict[str, Any]:
        return self._get(
            "/me",
            capability=GraphCapability.SIGN_IN,
            params={"$select": "id,displayName,userPrincipalName"},
        )

    def list_operator_chats(self) -> PaginatedCollectionResult:
        collected: list[dict[str, Any]] = []
        next_link: str | None = None
        pages = 0
        complete = True
        while pages < self._max_chat_list_pages:
            pages += 1
            if next_link:
                payload = self._get_absolute(
                    safe_graph_url_from_next_link(next_link),
                    capability=GraphCapability.TEAMS_CHAT_READ_BASIC,
                )
            else:
                payload = self.list_operator_chats_page()
            chats, next_link = parse_chat_page(payload)
            collected.extend(chats)
            if not next_link:
                break
        if next_link:
            complete = False
        return PaginatedCollectionResult(items=tuple(collected), complete=complete)

    def list_operator_chats_page(
        self,
        *,
        next_url: str | None = None,
    ) -> dict[str, Any]:
        if next_url:
            return self._get_absolute(
                safe_graph_url_from_next_link(next_url),
                capability=GraphCapability.TEAMS_CHAT_READ_BASIC,
            )
        return self._get(
            "/me/chats",
            capability=GraphCapability.TEAMS_CHAT_READ_BASIC,
            params={"$top": "50"},
        )

    def get_chat(self, chat_id: str) -> dict[str, Any]:
        encoded = quote(chat_id.strip(), safe="")
        return self._get(
            f"/chats/{encoded}",
            capability=GraphCapability.TEAMS_CHAT_READ_BASIC,
            params={"$select": "id,chatType"},
        )

    def resolve_user_by_exact_upn(
        self,
        upn: str,
    ) -> tuple[TeamsGraphUser, ...] | None:
        escaped = upn.replace("'", "''")
        payload = self._get(
            "/users",
            capability=GraphCapability.USERS_READ,
            params={
                "$filter": f"userPrincipalName eq '{escaped}'",
                "$select": "id,displayName,userPrincipalName,userType,externalUserState",
                "$top": "2",
            },
        )
        values = payload.get("value")
        if not isinstance(values, list):
            return None
        users: list[TeamsGraphUser] = []
        for item in values:
            if not isinstance(item, dict):
                continue
            user_id = item.get("id")
            if not isinstance(user_id, str) or not user_id.strip():
                continue
            users.append(
                TeamsGraphUser(
                    id=user_id.strip(),
                    display_name=(
                        str(item.get("displayName")).strip()
                        if item.get("displayName")
                        else None
                    ),
                    user_principal_name=(
                        str(item.get("userPrincipalName")).strip()
                        if item.get("userPrincipalName")
                        else None
                    ),
                    user_type=(
                        str(item.get("userType")).strip()
                        if item.get("userType")
                        else None
                    ),
                    external_user_state=(
                        str(item.get("externalUserState")).strip()
                        if item.get("externalUserState")
                        else None
                    ),
                )
            )
        return tuple(users)

    def list_chat_members(
        self,
        chat_id: str,
    ) -> PaginatedCollectionResult:
        if not chat_id.strip():
            raise ValueError("Chat identifier is required.")
        encoded = quote(chat_id.strip(), safe="")
        path = f"/chats/{encoded}/members"
        collected: list[Any] = []
        next_link: str | None = None
        pages = 0
        complete = True
        while pages < self._max_member_pages:
            pages += 1
            if next_link:
                payload = self._get_absolute(
                    safe_graph_url_from_next_link(next_link),
                    capability=GraphCapability.TEAMS_CHAT_READ_BASIC,
                )
            else:
                payload = self._get(
                    path,
                    capability=GraphCapability.TEAMS_CHAT_READ_BASIC,
                    params=None,
                )
            members, next_link = parse_member_page(payload)
            collected.extend(members)
            if not next_link:
                break
        if next_link:
            complete = False
        return PaginatedCollectionResult(items=tuple(collected), complete=complete)

    def send_checkpoint_test_message(
        self,
        destination: TeamsDestination,
    ) -> TeamsGraphMessageResult:
        """Send the fixed Checkpoint A dummy message only."""

        return self.send_teams_chat_text_message(
            destination,
            content=CHECKPOINT_A_TEST_MESSAGE,
            checkpoint_only=True,
        )

    def send_teams_chat_text_message(
        self,
        destination: TeamsDestination,
        *,
        content: str,
        checkpoint_only: bool = False,
    ) -> TeamsGraphMessageResult:
        if checkpoint_only and content != CHECKPOINT_A_TEST_MESSAGE:
            raise ValueError("Checkpoint A supports only the fixed test message payload.")
        if not checkpoint_only and content == CHECKPOINT_A_TEST_MESSAGE:
            raise ValueError("Use send_checkpoint_test_message for the Checkpoint A dummy payload.")
        if not content.strip():
            raise ValueError("Message content is required.")
        if len(content) > 28_000:
            raise ValueError("Message content exceeds the Teams size limit.")
        if not destination.chat_id.strip():
            raise ValueError("Verified chat identifier is required.")
        chat_id = quote(destination.chat_id.strip(), safe="")
        body = {"body": {"contentType": "text", "content": content}}
        return self._post(
            f"/chats/{chat_id}/messages",
            capability=GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
            json_body=body,
        )

    def send_teams_chat_message_body(
        self,
        destination: TeamsDestination,
        *,
        body: Mapping[str, object],
    ) -> TeamsGraphMessageResult:
        """POST a pre-built chatMessage body (Adaptive Card attachments, etc.)."""

        serialized = json.dumps(dict(body), separators=(",", ":"), ensure_ascii=False)
        if len(serialized.encode("utf-8")) > 28_000:
            raise ValueError("Message body exceeds the Teams size limit.")
        if not destination.chat_id.strip():
            raise ValueError("Verified chat identifier is required.")
        chat_id = quote(destination.chat_id.strip(), safe="")
        return self._post(
            f"/chats/{chat_id}/messages",
            capability=GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
            json_body=body,
        )

    def soft_delete_chat_message(
        self,
        *,
        sender_user_id: str,
        chat_id: str,
        message_id: str,
    ) -> None:
        if not sender_user_id.strip():
            raise ValueError("Sender user identifier is required.")
        if not chat_id.strip():
            raise ValueError("Chat identifier is required.")
        if not message_id.strip():
            raise ValueError("Message identifier is required.")
        user = quote(sender_user_id.strip(), safe="")
        chat = quote(chat_id.strip(), safe="")
        message = quote(message_id.strip(), safe="")
        self._post_no_content(
            f"/users/{user}/chats/{chat}/messages/{message}/softDelete",
            capability=GraphCapability.TEAMS_CHAT_READWRITE,
        )

    def _send_chat_message_body(
        self,
        destination: TeamsDestination,
        *,
        content: str,
        capability: GraphCapability,
    ) -> TeamsGraphMessageResult:
        if capability not in TEAMS_CHECKPOINT_CAPABILITIES:
            raise ValueError("Unsupported Teams messaging capability.")
        return self.send_teams_chat_text_message(
            destination,
            content=content,
            checkpoint_only=(content == CHECKPOINT_A_TEST_MESSAGE),
        )

    def _get(
        self,
        path: str,
        *,
        capability: GraphCapability,
        params: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        safe_path = "/" + path.lstrip("/")
        payload, _response = self._request_json(
            "GET",
            f"{GRAPH_BASE_URL}{safe_path}",
            capability=capability,
            params=params,
            log_path=safe_path,
        )
        return payload

    def _get_absolute(
        self,
        url: str,
        *,
        capability: GraphCapability,
    ) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != GRAPH_HOST:
            raise ValueError("Untrusted Graph URL.")
        if not parsed.path.startswith("/v1.0/"):
            raise ValueError("Graph URL must target v1.0.")
        payload, _response = self._request_json(
            "GET",
            url,
            capability=capability,
            params=None,
            log_path=_safe_log_path(url),
        )
        return payload

    def _post(
        self,
        path: str,
        *,
        capability: GraphCapability,
        json_body: Mapping[str, object],
    ) -> TeamsGraphMessageResult:
        safe_path = "/" + path.lstrip("/")
        payload, response = self._request_json(
            "POST",
            f"{GRAPH_BASE_URL}{safe_path}",
            capability=capability,
            params=None,
            log_path=safe_path,
            json_body=json_body,
        )
        message_id = payload.get("id") if isinstance(payload.get("id"), str) else None
        if not message_id or not message_id.strip():
            raise GraphRequestError(
                GraphErrorDetails(
                    status=201,
                    code="missing_message_id",
                    message=(
                        "Microsoft Graph accepted the message but did not return "
                        "a message identifier."
                    ),
                    request_id=response.headers.get("request-id"),
                    retries=0,
                )
            )
        return TeamsGraphMessageResult(
            http_status=response.status_code,
            message_id=message_id.strip(),
            request_id=response.headers.get("request-id"),
        )

    def _post_no_content(
        self,
        path: str,
        *,
        capability: GraphCapability,
    ) -> None:
        safe_path = "/" + path.lstrip("/")
        _payload, response = self._request_json(
            "POST",
            f"{GRAPH_BASE_URL}{safe_path}",
            capability=capability,
            params=None,
            log_path=safe_path,
            json_body=None,
            expect_no_content=True,
        )
        if response.status_code != 204:
            raise GraphRequestError(
                GraphErrorDetails(
                    status=response.status_code,
                    code="unexpected_status",
                    message="Microsoft Graph did not accept the soft-delete request.",
                    request_id=response.headers.get("request-id"),
                    retries=0,
                )
            )

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        capability: GraphCapability,
        params: Mapping[str, str] | None,
        log_path: str,
        json_body: Mapping[str, object] | None = None,
        expect_no_content: bool = False,
    ) -> tuple[dict[str, Any], Any]:
        token = self._auth.acquire_access_token(frozenset({capability}))
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        started = time.monotonic()
        try:
            if method == "GET":
                response = self._http.get(
                    url,
                    headers=headers,
                    params=dict(params or {}),
                    timeout=self._timeout,
                )
            else:
                if json_body is not None:
                    response = self._http.post(
                        url,
                        headers=headers,
                        json=dict(json_body),
                        timeout=self._timeout,
                    )
                else:
                    response = self._http.post(
                        url,
                        headers=headers,
                        timeout=self._timeout,
                    )
        except requests.RequestException as error:
            raise GraphNetworkError(
                GraphErrorDetails(
                    status=None,
                    code="network_error",
                    message=(
                        "Microsoft Graph could not be reached: "
                        f"{type(error).__name__}"
                    ),
                    retries=0,
                )
            ) from error
        duration_ms = int((time.monotonic() - started) * 1000)
        self._logger.info(
            "Graph %s %s status=%s duration_ms=%s request_id=%s",
            method,
            log_path,
            response.status_code,
            duration_ms,
            response.headers.get("request-id"),
        )
        if response.status_code == 401:
            raise GraphAuthenticationExpiredError(
                _error_details(response, 0, None, token)
            )
        if response.status_code == 403:
            raise GraphPermissionError(_error_details(response, 0, None, token))
        if response.status_code == 404:
            raise GraphNotFoundError(_error_details(response, 0, None, token))
        if response.status_code == 429:
            retry_after = _retry_after(response.headers.get("Retry-After"))
            raise GraphRequestError(_error_details(response, 0, retry_after, token))
        if expect_no_content and response.status_code == 204:
            return {}, response
        if method == "POST" and response.status_code == 201:
            try:
                payload = response.json()
            except ValueError as error:
                raise GraphRequestError(
                    GraphErrorDetails(
                        status=201,
                        code="invalid_json",
                        message="Microsoft Graph returned invalid JSON.",
                        request_id=response.headers.get("request-id"),
                        retries=0,
                    )
                ) from error
            if not isinstance(payload, dict):
                raise GraphRequestError(
                    GraphErrorDetails(
                        status=201,
                        code="invalid_response",
                        message="Microsoft Graph returned an unexpected response.",
                        request_id=response.headers.get("request-id"),
                        retries=0,
                    )
                )
            return payload, response
        if 200 <= response.status_code < 300:
            try:
                payload = response.json()
            except ValueError as error:
                raise GraphRequestError(
                    GraphErrorDetails(
                        status=response.status_code,
                        code="invalid_json",
                        message="Microsoft Graph returned invalid JSON.",
                        request_id=response.headers.get("request-id"),
                        retries=0,
                    )
                ) from error
            if not isinstance(payload, dict):
                raise GraphRequestError(
                    GraphErrorDetails(
                        status=response.status_code,
                        code="invalid_response",
                        message="Microsoft Graph returned an unexpected response.",
                        request_id=response.headers.get("request-id"),
                        retries=0,
                    )
                )
            return payload, response
        raise GraphRequestError(_error_details(response, 0, None, token))


def teams_checkpoint_scope_labels() -> tuple[str, ...]:
    return scopes_for(TEAMS_CHECKPOINT_CAPABILITIES)
