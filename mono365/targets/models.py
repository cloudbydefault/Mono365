"""Target identity and immutable snapshot provenance."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from mono365.current_data.models import DeviceSummary, UserSummary


class TargetType(str, Enum):
    USER = "user"
    DEVICE = "device"


@dataclass(frozen=True, slots=True)
class TargetIdentity:
    target_type: TargetType
    stable_identifier: str
    display_label: str
    primary_identifier: str
    source_family: str
    source_snapshot: Path
    captured_at: datetime

    @property
    def selection_key(self) -> tuple[TargetType, str]:
        return (self.target_type, self.stable_identifier.casefold())

    @classmethod
    def from_user(cls, user: UserSummary) -> TargetIdentity:
        identifier = user.object_id or user.upn or user.mail
        if not identifier:
            raise ValueError("User has no stable snapshot identifier")
        return cls(
            target_type=TargetType.USER,
            stable_identifier=identifier,
            display_label=user.label,
            primary_identifier=user.primary_identifier,
            source_family=user.provenance.family,
            source_snapshot=user.provenance.snapshot_path,
            captured_at=user.provenance.captured_at,
        )

    @classmethod
    def from_device(cls, device: DeviceSummary) -> TargetIdentity:
        identifier = device.stable_identifier
        if not identifier:
            raise ValueError("Device has no stable snapshot identifier")
        return cls(
            target_type=TargetType.DEVICE,
            stable_identifier=identifier,
            display_label=device.label,
            primary_identifier=device.primary_identifier,
            source_family=device.provenance.family,
            source_snapshot=device.provenance.snapshot_path,
            captured_at=device.provenance.captured_at,
        )
