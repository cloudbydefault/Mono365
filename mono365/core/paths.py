"""Platform-specific paths for mutable Mono365 data."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


APP_DIRECTORY_NAME = "Mono365"


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved locations for user-owned application data."""

    root: Path

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def settings_file(self) -> Path:
        return self.config / "settings.json"

    @property
    def deployment_file(self) -> Path:
        return self.root / "deployment.json"

    @property
    def teams_export_deployment_file(self) -> Path:
        return self.config / "teams_export_deployment.json"

    @property
    def activity_audit_file(self) -> Path:
        return self.config / "activity_audit.jsonl"

    @property
    def teams_tap_cleanup_file(self) -> Path:
        return self.config / "teams_tap_cleanup.json"

    @property
    def teams_tap_cleanup_signing_key(self) -> Path:
        return self.config / "tap_cleanup_signing.key"

    @property
    def teams_tap_sharing_authorization_file(self) -> Path:
        return self.config / "teams_tap_sharing_authorization.json"

    @property
    def asset_handover_database(self) -> Path:
        return self.root / "asset_handover.sqlite3"

    @property
    def asset_handover_dir(self) -> Path:
        return self.root / "asset_handover"

    def ensure_directories(self) -> None:
        """Create the runtime directory layout when the application starts."""

        for directory in (self.config, self.cache, self.logs, self.reports):
            directory.mkdir(parents=True, exist_ok=True)


def application_data_root(
    *,
    platform: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Return the platform-appropriate data root without creating it."""

    current_platform = platform or sys.platform
    user_home = home or Path.home()
    environment = environ if environ is not None else os.environ

    if current_platform == "darwin":
        return user_home / "Library" / "Application Support" / APP_DIRECTORY_NAME
    if current_platform == "win32":
        local_app_data = environment.get("LOCALAPPDATA")
        if not local_app_data:
            raise RuntimeError("LOCALAPPDATA is required on Windows")
        return Path(local_app_data) / APP_DIRECTORY_NAME

    return user_home / ".local" / "share" / APP_DIRECTORY_NAME


def get_app_paths() -> AppPaths:
    """Resolve all application data paths for the current platform."""

    return AppPaths(application_data_root())
