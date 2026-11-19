"""Authentication verification without retrieving Teams messages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import requests

from mono365.core.tls import configure_native_tls_trust
from mono365.teams.export.auth.client_credentials import TeamsExportClientCredentialsProvider
from mono365.teams.export.constants import GRAPH_V1_BASE
from mono365.teams.export.errors import TeamsExportAuthError

PROBE_PATH = "/organization"
PROBE_TIMEOUT_S = 30.0


class HttpSessionFactory(Protocol):
    def __call__(self) -> requests.Session: ...


@dataclass(frozen=True, slots=True)
class TeamsExportAuthProbeResult:
    token_acquired: bool
    endpoint_reachable: bool
    tenant_id: str
    detail: str


def probe_client_credentials(
    *,
    tenant_id: str,
    client_id: str,
    client_secret: str,
    expected_tenant_id: str,
    session_factory: HttpSessionFactory | None = None,
) -> TeamsExportAuthProbeResult:
    """Acquire a token and call a lightweight Graph endpoint (not getAllMessages)."""

    if tenant_id.strip().casefold() != expected_tenant_id.strip().casefold():
        raise TeamsExportAuthError(
            "Teams Export application tenant does not match deployment.",
            code="tenant_mismatch",
        )
    provider = TeamsExportClientCredentialsProvider(
        tenant_id=tenant_id,
        client_id=client_id,
        client_secret=client_secret,
        acquire_timeout_s=PROBE_TIMEOUT_S,
    )
    session = session_factory() if session_factory else requests.Session()
    own_session = session_factory is None
    try:
        token = provider.acquire_token()
        configure_native_tls_trust()
        response = session.get(
            f"{GRAPH_V1_BASE}{PROBE_PATH}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=PROBE_TIMEOUT_S,
            allow_redirects=False,
        )
        reachable = response.status_code in {200, 403}
        detail = "Token acquired."
        if response.status_code == 403:
            detail = (
                "Token acquired; Graph returned 403 for organization read. "
                "Chat.Read.All does not include organization metadata but credentials "
                "may still be valid for chat export."
            )
        elif response.status_code != 200:
            detail = f"Token acquired; Graph probe returned HTTP {response.status_code}."
        return TeamsExportAuthProbeResult(
            token_acquired=True,
            endpoint_reachable=reachable,
            tenant_id=provider.identity.tenant_id,
            detail=detail,
        )
    finally:
        provider.clear()
        if own_session:
            session.close()