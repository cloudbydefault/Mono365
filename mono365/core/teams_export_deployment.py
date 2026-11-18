"""Optional Teams Chat Export application settings (non-secret only)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from mono365.core.deployment import DeploymentConfig


@dataclass(frozen=True, slots=True)
class TeamsExportDeploymentConfig:
    """Dedicated export app client ID; tenant is always inherited from deployment."""

    enabled: bool = False
    application_client_id: str | None = None

    def __post_init__(self) -> None:
        client = self.application_client_id
        if client is not None and not client.strip():
            object.__setattr__(self, "application_client_id", None)
        elif client is not None:
            object.__setattr__(
                self, "application_client_id", _canonical_uuid(client, "application")
            )

    def effective_client_id(self, deployment: DeploymentConfig | None) -> str | None:
        if not self.enabled or deployment is None:
            return None
        return self.application_client_id

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> TeamsExportDeploymentConfig:
        enabled = bool(values.get("enabled", False))
        client = values.get("application_client_id")
        if client is not None and not isinstance(client, str):
            raise ValueError("application_client_id must be a string when set")
        return cls(enabled=enabled, application_client_id=client)

    def tenant_id(self, deployment: DeploymentConfig | None) -> str | None:
        if deployment is None:
            return None
        return deployment.tenant_id


class TeamsExportDeploymentConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> TeamsExportDeploymentConfig:
        if not self.path.exists():
            return TeamsExportDeploymentConfig()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Could not read Teams export deployment from {self.path}"
            ) from error
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"Teams export deployment in {self.path} must be a JSON object"
            )
        try:
            return TeamsExportDeploymentConfig.from_mapping(payload)
        except ValueError as error:
            raise RuntimeError(
                f"Teams export deployment in {self.path} is invalid: {error}"
            ) from error

    def save(self, config: TeamsExportDeploymentConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        payload: dict[str, Any] = {"enabled": config.enabled}
        if config.application_client_id is not None:
            payload["application_client_id"] = config.application_client_id
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)


def _canonical_uuid(value: str, label: str) -> str:
    try:
        return str(UUID(value.strip()))
    except (ValueError, AttributeError) as error:
        raise ValueError(f"Teams export {label} ID must be a GUID") from error