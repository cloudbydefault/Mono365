"""Sanitize Exchange/PowerShell error text before UI or audit."""

from __future__ import annotations

import re

_MAX_LENGTH = 400
_BEARER_PATTERN = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_CONTROL_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")


def sanitize_exchange_error(message: str | None) -> str:
    if not message:
        return "Exchange Online operation failed."
    cleaned = _CONTROL_PATTERN.sub(" ", message)
    cleaned = _BEARER_PATTERN.sub("Bearer [redacted]", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > _MAX_LENGTH:
        cleaned = cleaned[: _MAX_LENGTH - 3].rstrip() + "..."
    return cleaned or "Exchange Online operation failed."
