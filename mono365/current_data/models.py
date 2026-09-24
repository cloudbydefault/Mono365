"""Snapshot-derived entity summaries for operational context."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True, slots=True)
class SnapshotProvenance:
    family: str
    snapshot_path: Path
    captured_at: datetime
    source_row: int


@dataclass(frozen=True, slots=True)
class UserSummary:
    object_id: str | None
    display_name: str | None
    upn: str | None
    mail: str | None
    account_enabled: bool | None
    user_type: str | None
    department: str | None
    job_title: str | None
    manager: str | None
    created_at: str | None
    last_activity: str | None
    provenance: SnapshotProvenance
    raw_values: Mapping[str, str]

    @property
    def primary_identifier(self) -> str:
        return self.upn or self.mail or self.object_id or self.display_name or "Unknown user"

    @property
    def label(self) -> str:
        return self.display_name or self.primary_identifier


@dataclass(frozen=True, slots=True)
class DeviceSummary:
    device_name: str | None
    serial_number: str | None
    intune_device_id: str | None
    entra_device_id: str | None
    autopilot_object_id: str | None
    associated_upn: str | None
    platform: str | None
    operating_system: str | None
    compliance: str | None
    ownership: str | None
    last_sync: str | None
    provenance: SnapshotProvenance
    raw_values: Mapping[str, str]

    @property
    def stable_identifier(self) -> str | None:
        return (
            self.intune_device_id
            or self.autopilot_object_id
            or self.entra_device_id
            or self.serial_number
        )

    @property
    def primary_identifier(self) -> str:
        return self.serial_number or self.device_name or self.stable_identifier or "Unknown device"

    @property
    def label(self) -> str:
        return self.device_name or self.primary_identifier


@dataclass(frozen=True, slots=True)
class CurrentSearchResult:
    kind: str
    label: str
    primary_identifier: str
    secondary_text: str
    entity: UserSummary | DeviceSummary
