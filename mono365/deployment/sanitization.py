"""Sanitize bootstrap PowerShell/Graph text before UI or logs."""

from __future__ import annotations

import re

_MAX_LENGTH = 400
_BEARER_PATTERN = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_CONTROL_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")
_TOKEN_KEY_PATTERN = re.compile(
    r"(access_token|refresh_token|id_token|accesstoken|refreshtoken|idtoken)",
    re.IGNORECASE,
)

INSUFFICIENT_PRIVILEGE_MESSAGE = (
    "The signed-in account does not have sufficient application-management "
    "permissions or Entra administrator role."
)
WRONG_TENANT_MESSAGE = (
    "Wrong tenant — authenticated tenant does not match Mono365 deployment "
    "configuration."
)
APP_NOT_FOUND_MESSAGE = (
    "Mono365 App Registration was not found for the configured Client ID."
)


def sanitize_deployment_error(message: str | None) -> str:
    if not message:
        return "Deployment Assistant operation failed."
    cleaned = _CONTROL_PATTERN.sub(" ", message)
    cleaned = _BEARER_PATTERN.sub("Bearer [redacted]", cleaned)
    cleaned = _TOKEN_KEY_PATTERN.sub("[redacted]", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > _MAX_LENGTH:
        cleaned = cleaned[: _MAX_LENGTH - 3].rstrip() + "..."
    return cleaned or "Deployment Assistant operation failed."


TOKEN_FIELD_NAMES = frozenset(
    {
        "accesstoken",
        "access_token",
        "authorization",
        "token",
        "idtoken",
        "id_token",
        "refreshtoken",
        "refresh_token",
    }
)


def payload_contains_token_fields(payload: object) -> bool:
    if isinstance(payload, dict):
        for key, value in payload.items():
            normalized = str(key).replace("-", "").replace("_", "").casefold()
            if normalized in TOKEN_FIELD_NAMES or "token" in normalized:
                return True
            if payload_contains_token_fields(value):
                return True
        return False
    if isinstance(payload, list):
        return any(payload_contains_token_fields(item) for item in payload)
    return False
