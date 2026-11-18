"""Teams chat export errors."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TeamsExportError(Exception):
    message: str
    code: str = "export_failed"

    def __str__(self) -> str:
        return self.message


class TeamsExportNotAuthorizedError(TeamsExportError):
    def __init__(self, message: str = "Export is not authorized for live retrieval.") -> None:
        super().__init__(message, code="not_authorized")


class TeamsExportTenantMismatchError(TeamsExportError):
    def __init__(self, message: str = "Export user tenant does not match authorization.") -> None:
        super().__init__(message, code="tenant_mismatch")


class TeamsExportCancelledError(TeamsExportError):
    def __init__(self, message: str = "Export was cancelled.") -> None:
        super().__init__(message, code="cancelled")


class TeamsExportPathError(TeamsExportError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="path_error")


class TeamsExportGraphError(TeamsExportError):
    def __init__(self, message: str, *, code: str = "graph_error") -> None:
        super().__init__(message, code=code)


class TeamsExportAuthError(TeamsExportError):
    def __init__(self, message: str, *, code: str = "auth_failed") -> None:
        super().__init__(message, code=code)


class TeamsExportStagingError(TeamsExportError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "staging_cleanup_failed",
        residual_paths: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message, code=code)
        self.residual_paths = residual_paths