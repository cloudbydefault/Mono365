"""In-memory credential results; never persisted or logged."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class EphemeralCredentialKind(str, Enum):
    PASSWORD = "password"
    TEMPORARY_ACCESS_PASS = "temporary_access_pass"


@dataclass(frozen=True, slots=True)
class EphemeralCredential:
    operation_id: str
    target_object_id: str
    target_upn: str | None
    target_display_name: str | None
    kind: EphemeralCredentialKind
    secret_value: str = field(repr=False)
    expires_at: datetime | None = None
    is_usable_once: bool | None = None
    status_note: str | None = None
    lifetime_minutes: int | None = None
    starts_at: datetime | None = None
    authentication_method_id: str | None = None
    method_created_at: datetime | None = None

    def __repr__(self) -> str:
        return (
            f"EphemeralCredential(kind={self.kind.value}, "
            f"target_object_id={self.target_object_id!r}, redacted=True)"
        )


class EphemeralCredentialStore:
    """Session-scoped holder cleared on plan changes and sign-out."""

    def __init__(self) -> None:
        self._credentials: tuple[EphemeralCredential, ...] = ()

    @property
    def credentials(self) -> tuple[EphemeralCredential, ...]:
        return self._credentials

    def set_credentials(self, credentials: tuple[EphemeralCredential, ...]) -> None:
        self.clear()
        self._credentials = tuple(credentials)

    def clear(self) -> None:
        self._credentials = ()
