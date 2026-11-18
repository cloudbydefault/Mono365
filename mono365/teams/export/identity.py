"""Entra identity validation and message sender resolution."""

from __future__ import annotations

import re
import uuid
from typing import Any

from mono365.teams.export.errors import TeamsExportError

_ENTRA_GUID = re.compile(
    r"^[0-9a-fA-F]{8}-"
    r"[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{12}$"
)


def validate_entra_object_id(value: str) -> str:
    text = value.strip()
    if not _ENTRA_GUID.match(text):
        raise TeamsExportError(
            "Export target must be a canonical Entra user object ID (GUID).",
            code="invalid_user_id",
        )
    try:
        normalized = str(uuid.UUID(text))
    except ValueError as error:
        raise TeamsExportError(
            "Export target must be a canonical Entra user object ID (GUID).",
            code="invalid_user_id",
        ) from error
    return normalized


def resolve_sender(from_block: dict[str, Any] | None) -> tuple[str, str | None, str | None]:
    """Return display label, optional object/application id, sender kind."""

    if not isinstance(from_block, dict):
        return "Unknown", None, "unknown"

    user = from_block.get("user")
    if isinstance(user, dict):
        name = _first_non_empty(
            user.get("displayName"),
            user.get("id"),
        )
        return name or "Unknown user", _str_id(user.get("id")), "user"

    application = from_block.get("application")
    if isinstance(application, dict):
        name = _first_non_empty(application.get("displayName"), application.get("id"))
        return name or "Application", _str_id(application.get("id")), "application"

    device = from_block.get("device")
    if isinstance(device, dict):
        name = _first_non_empty(device.get("displayName"), device.get("id"))
        return name or "Device", _str_id(device.get("id")), "device"

    return "System", None, "system"


def _first_non_empty(*values: object) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _str_id(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None