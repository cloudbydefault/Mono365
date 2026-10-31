"""Shared token-acquisition boundary for deployment and development auth."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity


class GraphTokenProvider(Protocol):
    @property
    def public_session(self) -> GraphSession | None: ...

    def connect(self) -> GraphSession: ...

    def probe_capabilities(
        self,
        capabilities: Iterable[GraphCapability] | None = None,
    ) -> frozenset[GraphCapability]: ...

    def acquire_access_token(
        self,
        capabilities: frozenset[GraphCapability],
        *,
        force_refresh: bool = False,
    ) -> str: ...

    def request_capabilities_interactive(
        self,
        capabilities: Iterable[GraphCapability],
    ) -> GraphSession: ...

    def sign_out(self) -> None: ...

    def set_operator(self, operator: OperatorIdentity) -> GraphSession: ...
