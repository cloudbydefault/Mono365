"""Typed Mono365 deployment identity (Entra app and allowed tenant)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from mono365.graph.models import GraphConfiguration


@dataclass(frozen=True, slots=True)
class DeploymentConfig:
    """Non-secret deployment identity for a Mono365 installation."""

    tenant_id: str
    client_id: str
    organization_name: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", _canonical_uuid(self.tenant_id, "tenant"))
        object.__setattr__(self, "client_id", _canonical_uuid(self.client_id, "client"))
        name = self.organization_name
        if name is not None and not name.strip():
            object.__setattr__(self, "organization_name", None)
        elif name is not None:
            object.__setattr__(self, "organization_name", name.strip())

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> DeploymentConfig:
        tenant_id = values.get("tenant_id")
        client_id = values.get("client_id")
        if not isinstance(tenant_id, str) or not isinstance(client_id, str):
            raise ValueError("Deployment configuration requires tenant_id and client_id")
        organization = values.get("organization_name")
        return cls(
            tenant_id=tenant_id,
            client_id=client_id,
            organization_name=organization if isinstance(organization, str) else None,
        )


class DeploymentConfigStore:
    """Read and atomically write deployment.json."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> DeploymentConfig | None:
        if not self.path.exists():
            return None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read deployment from {self.path}") from error
        if not isinstance(payload, dict):
            raise RuntimeError(f"Deployment in {self.path} must be a JSON object")
        try:
            return DeploymentConfig.from_mapping(payload)
        except ValueError as error:
            raise RuntimeError(f"Deployment in {self.path} is invalid: {error}") from error

    def save(self, deployment: DeploymentConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        payload = {
            "client_id": deployment.client_id,
            "organization_name": deployment.organization_name,
            "tenant_id": deployment.tenant_id,
        }
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)


def graph_configuration_from(
    deployment: DeploymentConfig | None,
) -> GraphConfiguration | None:
    if deployment is None:
        return None
    return GraphConfiguration(deployment.tenant_id, deployment.client_id)


def deployment_identity(
    deployment: DeploymentConfig | None,
) -> tuple[str, str] | None:
    if deployment is None:
        return None
    return (deployment.tenant_id, deployment.client_id)


def organization_label(deployment: DeploymentConfig | None) -> str:
    if deployment is None:
        return "Not configured"
    if deployment.organization_name:
        return deployment.organization_name
    return "Configured"


def compact_tenant_id(tenant_id: str, *, head: int = 8, tail: int = 4) -> str:
    normalized = tenant_id.strip()
    if len(normalized) <= head + tail + 1:
        return normalized
    return f"{normalized[:head]}…{normalized[-tail:]}"


def tenant_header_label(
    deployment: DeploymentConfig | None,
    *,
    session_tenant_id: str | None = None,
    powershell_test: bool = False,
) -> str:
    if deployment is not None:
        return organization_label(deployment)
    if powershell_test and session_tenant_id:
        return compact_tenant_id(session_tenant_id)
    return "Not connected"


def _canonical_uuid(value: str, label: str) -> str:
    try:
        return str(UUID(value.strip()))
    except (ValueError, AttributeError) as error:
        raise ValueError(f"Deployment {label} ID must be a GUID") from error
