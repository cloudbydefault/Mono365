"""Small, typed JSON settings store."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class AppSettings:
    """User preferences that are safe to persist locally."""

    report_source: str | None = None
    confirm_destructive_actions: bool = True

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> AppSettings:
        """Load known values while ignoring fields from newer app versions."""

        return cls(
            report_source=_optional_string(values.get("report_source")),
            confirm_destructive_actions=_boolean(
                values.get("confirm_destructive_actions"),
                default=True,
            ),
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
        temporary_path.write_text(
            json.dumps(asdict(settings), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _boolean(value: object, *, default: bool) -> bool:
    return value if isinstance(value, bool) else default
