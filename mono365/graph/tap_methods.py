"""Read Temporary Access Pass authentication methods from Microsoft Graph."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError, GraphRequestError

_SECRET_FIELD = "temporaryAccessPass"


@dataclass(frozen=True, slots=True)
class TapAuthenticationMethod:
    """Non-secret TAP method metadata from Graph."""

    method_id: str
    created_at: datetime | None
    starts_at: datetime | None
    lifetime_minutes: int | None
    is_usable_once: bool | None
    is_usable: bool | None

    @property
    def expires_at(self) -> datetime | None:
        anchor = self.starts_at or self.created_at
        if anchor is None or self.lifetime_minutes is None or self.lifetime_minutes <= 0:
            return None
        return anchor + timedelta(minutes=self.lifetime_minutes)

    def status_label(self, *, now: datetime | None = None) -> str:
        reference = now or datetime.now(timezone.utc)
        if self.is_usable is False:
            return "Not usable"
        expires = self.expires_at
        if expires is not None and expires <= reference:
            return "Expired"
        return "Active"

    def matches_snapshot(self, other: TapAuthenticationMethod) -> bool:
        return (
            self.method_id == other.method_id
            and self.created_at == other.created_at
            and self.is_usable == other.is_usable
            and self.starts_at == other.starts_at
            and self.lifetime_minutes == other.lifetime_minutes
            and self.is_usable_once == other.is_usable_once
        )


def tap_methods_collection_path(user_object_id: str) -> str:
    escaped = quote(user_object_id.strip(), safe="")
    if not escaped:
        raise ValueError("User object ID is required.")
    return f"/users/{escaped}/authentication/temporaryAccessPassMethods"


def tap_method_item_path(user_object_id: str, method_id: str) -> str:
    base = tap_methods_collection_path(user_object_id)
    escaped_method = quote(method_id.strip(), safe="")
    if not escaped_method:
        raise ValueError("TAP method ID is required.")
    return f"{base}/{escaped_method}"


def list_user_tap_methods(
    client: GraphClient,
    user_object_id: str,
) -> tuple[TapAuthenticationMethod, ...]:
    payload = client.get(
        tap_methods_collection_path(user_object_id),
        capability=GraphCapability.USER_TAP_READWRITE,
    )
    values = payload.get("value")
    if not isinstance(values, list):
        raise TapMethodReadError(
            "Microsoft Graph returned an unexpected Temporary Access Pass methods payload."
        )
    methods: list[TapAuthenticationMethod] = []
    for item in values:
        if not isinstance(item, dict):
            raise TapMethodReadError(
                "Microsoft Graph returned an invalid Temporary Access Pass method entry."
            )
        methods.append(_parse_method(item))
    return tuple(methods)


def get_user_tap_method(
    client: GraphClient,
    user_object_id: str,
    method_id: str,
) -> TapAuthenticationMethod:
    payload = client.get(
        tap_method_item_path(user_object_id, method_id),
        capability=GraphCapability.USER_TAP_READWRITE,
    )
    return _parse_method(payload)


class TapMethodReadError(ValueError):
    """TAP method metadata could not be read safely."""


def read_user_tap_method_state(
    client: GraphClient,
    user_object_id: str,
) -> tuple[TapAuthenticationMethod | None, str | None]:
    """Return at most one TAP method or a safe operator-facing error."""

    try:
        methods = list_user_tap_methods(client, user_object_id)
    except GraphPermissionError:
        return None, (
            "Microsoft Graph denied access. Confirm UserAuthMethod-TAP.ReadWrite.All "
            "and an Entra administrator role for this operator."
        )
    except GraphNotFoundError:
        return None, "User or TAP method collection was not found."
    except GraphNetworkError:
        return None, "Network error while reading Temporary Access Pass metadata."
    except GraphRequestError as error:
        return None, error.details.message or "Could not read Temporary Access Pass metadata."
    except TapMethodReadError as error:
        return None, str(error)

    if not methods:
        return None, None
    if len(methods) > 1:
        return None, (
            "Multiple Temporary Access Pass methods were returned. "
            "Mono365 will not revoke automatically; resolve manually in Entra."
        )
    return methods[0], None


def _reject_non_null_tap_secret(payload: Mapping[str, Any]) -> None:
    if _SECRET_FIELD not in payload:
        return
    secret = payload.get(_SECRET_FIELD)
    if secret is None:
        return
    raise TapMethodReadError(
        "Graph returned a Temporary Access Pass secret in a read response."
    )


def _parse_method(payload: dict[str, Any]) -> TapAuthenticationMethod:
    _reject_non_null_tap_secret(payload)
    method_id = payload.get("id")
    if not isinstance(method_id, str) or not method_id.strip():
        raise TapMethodReadError("TAP method identifier is missing.")
    return TapAuthenticationMethod(
        method_id=method_id.strip(),
        created_at=_parse_datetime(payload.get("createdDateTime")),
        starts_at=_parse_datetime(payload.get("startDateTime")),
        lifetime_minutes=_parse_int(payload.get("lifetimeInMinutes")),
        is_usable_once=_parse_bool(payload.get("isUsableOnce")),
        is_usable=_parse_bool(payload.get("isUsable")),
    )


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _parse_int(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _parse_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
