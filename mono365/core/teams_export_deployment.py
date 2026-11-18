"""Optional Teams Chat Export application settings (non-secret only)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from mono365.core.deployment import DeploymentConfig


SAME_CLIENT_AS_MONO365_MESSAGE = (
    "Teams Export must use a dedicated Entra application. "
    "It cannot share the Mono365 desktop client ID."
)


@dataclass(frozen=True, slots=True)
class TeamsExportDeploymentConfig:
    """Dedicated export app client ID; tenant is always inherited from deployment."""

    enabled: bool = False
    application_client_id: str | None = None

    def __post_init__(self) -> None:
        client = self.application_client_id
        if client is None:
            return
        if not str(client).strip():
            raise ValueError(
                "application_client_id cannot be empty when provided."
            )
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
            config = TeamsExportDeploymentConfig.from_mapping(payload)
        except ValueError as error:
            raise RuntimeError(
                f"Teams export deployment in {self.path} is invalid: {error}"
            ) from error
        return config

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


def export_configuration_fingerprint(
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
) -> str:
    client = export_config.application_client_id or ""
    return (
        f"{deployment.tenant_id.casefold()}:{deployment.client_id.casefold()}:"
        f"{int(export_config.enabled)}:{client.casefold()}"
    )


def validate_teams_export_configuration(
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
) -> None:
    """Reject invalid export identity; fail-closed for enabled configurations."""

    client_id = export_config.application_client_id
    if client_id and _same_guid(client_id, deployment.client_id):
        raise ValueError(SAME_CLIENT_AS_MONO365_MESSAGE)
    if not export_config.enabled:
        return
    if not client_id:
        raise ValueError(
            "Teams Chat Export is enabled but no dedicated application client ID is configured."
        )


def _canonical_uuid(value: str, label: str) -> str:
    try:
        return str(UUID(value.strip()))
    except (ValueError, AttributeError) as error:
        raise ValueError(f"Teams export {label} ID must be a GUID") from error


def _same_guid(left: str, right: str) -> bool:
    try:
        return UUID(left.strip()) == UUID(right.strip())
    except (ValueError, AttributeError):
        return left.strip().casefold() == right.strip().casefold()