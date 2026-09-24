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
class UserIdentityHints:
    object_id: str | None = None
    upn: str | None = None
    mail: str | None = None
    display_name: str | None = None
    account_enabled: bool | None = None
    user_type: str | None = None


@dataclass(frozen=True, slots=True)
class DeviceIdentityHints:
    intune_device_id: str | None = None
    entra_device_id: str | None = None
    autopilot_object_id: str | None = None
    serial_number: str | None = None
    device_name: str | None = None


@dataclass(frozen=True, slots=True)
class TargetIdentity:
    target_type: TargetType
    stable_identifier: str
    display_label: str
    primary_identifier: str
    source_family: str
    source_snapshot: Path
    captured_at: datetime
    user_hints: UserIdentityHints | None = None
    device_hints: DeviceIdentityHints | None = None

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
            user_hints=UserIdentityHints(
                object_id=user.object_id,
                upn=user.upn,
                mail=user.mail,
                display_name=user.display_name,
                account_enabled=user.account_enabled,
                user_type=user.user_type,
            ),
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
            device_hints=DeviceIdentityHints(
                intune_device_id=device.intune_device_id,
                entra_device_id=device.entra_device_id,
                autopilot_object_id=device.autopilot_object_id,
                serial_number=device.serial_number,
                device_name=device.device_name,
            ),
        )
