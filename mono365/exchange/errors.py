"""Safe Exchange Online errors (no secrets)."""

from __future__ import annotations


class ExchangeError(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: str = "exchange_error",
        ambiguity: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.ambiguity = ambiguity


class ExchangeProtocolError(ExchangeError):
    pass


class ExchangePermissionError(ExchangeError):
    pass


class ExchangeSessionError(ExchangeError):
    pass
