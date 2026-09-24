"""Small, typed JSON settings store."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any


class ReportSourceMode(str, Enum):
    """Supported filesystem report-source locations."""

    LOCAL = "local"
    EXTERNAL = "external"


@dataclass(frozen=True, slots=True)
class AppSettings:
    """User preferences that are safe to persist locally."""

    report_source_mode: ReportSourceMode = ReportSourceMode.LOCAL
    external_report_source: str | None = None
    confirm_destructive_actions: bool = True
    graph_tenant_id: str | None = None
    graph_client_id: str | None = None

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> AppSettings:
        """Load known values and migrate the v0.1 ``report_source`` field."""

        legacy_source = _optional_string(values.get("report_source"))
        raw_mode = values.get("report_source_mode")
        if raw_mode is None and legacy_source is not None:
            mode = ReportSourceMode.EXTERNAL
        else:
            try:
                mode = ReportSourceMode(raw_mode or ReportSourceMode.LOCAL.value)
            except ValueError:
                mode = ReportSourceMode.LOCAL

        return cls(
            report_source_mode=mode,
            external_report_source=(
                _optional_string(values.get("external_report_source"))
                or legacy_source
            ),
            confirm_destructive_actions=_boolean(
                values.get("confirm_destructive_actions"),
                default=True,
            ),
            graph_tenant_id=_optional_string(values.get("graph_tenant_id")),
            graph_client_id=_optional_string(values.get("graph_client_id")),
        )


class SettingsStore:
    """Read and atomically write application settings."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()

        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read settings from {self.path}") from error

        if not isinstance(payload, dict):
            raise RuntimeError(f"Settings in {self.path} must be a JSON object")
        return AppSettings.from_mapping(payload)

    def save(self, settings: AppSettings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        payload = {
            "confirm_destructive_actions": settings.confirm_destructive_actions,
            "external_report_source": settings.external_report_source,
            "graph_client_id": settings.graph_client_id,
            "graph_tenant_id": settings.graph_tenant_id,
            "report_source_mode": settings.report_source_mode.value,
        }
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _boolean(value: object, *, default: bool) -> bool:
    return value if isinstance(value, bool) else default
