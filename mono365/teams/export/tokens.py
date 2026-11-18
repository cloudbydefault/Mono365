"""Injectable app-only token provider for Teams export."""

from __future__ import annotations

from typing import Protocol


class TeamsExportTokenProvider(Protocol):
    def acquire_token(self, *, force_refresh: bool = False) -> str: ...