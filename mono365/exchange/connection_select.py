"""Select an active Exchange connection row for tenant binding."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mono365.exchange.tenant import normalize_tenant_id


@dataclass(frozen=True, slots=True)
class ConnectionSelectionResult:
    row: dict[str, Any] | None
    wrong_tenant_active: bool = False


def select_active_connection(
    connections: list[dict[str, Any]],
    *,
    expected_tenant_id: str,
    expected_user_principal_name: str | None = None,
) -> ConnectionSelectionResult:
    expected_tenant = normalize_tenant_id(expected_tenant_id)
    active = [
        row
        for row in connections
        if str(row.get("state") or "").casefold() == "connected"
    ]
    if not active:
        return ConnectionSelectionResult(row=None, wrong_tenant_active=False)
    tenant_matches = [
        row
        for row in active
        if normalize_tenant_id(str(row.get("tenant_id") or "")) == expected_tenant
    ]
    if not tenant_matches:
        return ConnectionSelectionResult(row=None, wrong_tenant_active=True)
    if expected_user_principal_name:
        upn_key = expected_user_principal_name.casefold()
        upn_matches = [
            row
            for row in tenant_matches
            if str(row.get("user_principal_name") or "").casefold() == upn_key
        ]
        if upn_matches:
            tenant_matches = upn_matches
    tenant_matches.sort(key=lambda row: str(row.get("connection_id") or ""))
    return ConnectionSelectionResult(row=tenant_matches[0], wrong_tenant_active=False)
