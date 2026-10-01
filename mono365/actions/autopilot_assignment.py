"""Frozen read-only models for Autopilot user assignment."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class AutopilotAssignmentIntent(str, Enum):
    ASSIGN = "assign"
    REASSIGN = "reassign"
    NO_CHANGE = "no_change"


@dataclass(frozen=True, slots=True)
class AutopilotAssignmentUser:
    object_id: str
    display_name: str
    user_principal_name: str
    addressable_user_name: str
    account_enabled: bool


@dataclass(frozen=True, slots=True)
class AutopilotAssignmentDevice:
    autopilot_id: str
    serial_number: str | None
    manufacturer: str | None
    model: str | None
    group_tag: str | None
    enrollment_state: str | None
    current_user_principal_name: str | None
    current_addressable_user_name: str | None
    intent: AutopilotAssignmentIntent


@dataclass(frozen=True, slots=True)
class AutopilotAssignmentScope:
    tenant_id: str
    target_user: AutopilotAssignmentUser
    devices: tuple[AutopilotAssignmentDevice, ...]

    def intent_counts(self) -> tuple[int, int, int]:
        assign = reassign = no_change = 0
        for device in self.devices:
            if device.intent is AutopilotAssignmentIntent.ASSIGN:
                assign += 1
            elif device.intent is AutopilotAssignmentIntent.REASSIGN:
                reassign += 1
            else:
                no_change += 1
        return assign, reassign, no_change


def classify_autopilot_assignment_intent(
    current_user_principal_name: str | None,
    target_user_principal_name: str,
) -> AutopilotAssignmentIntent:
    current = (current_user_principal_name or "").strip()
    target = target_user_principal_name.strip()
    if not current:
        return AutopilotAssignmentIntent.ASSIGN
    if current.casefold() == target.casefold():
        return AutopilotAssignmentIntent.NO_CHANGE
    return AutopilotAssignmentIntent.REASSIGN


def device_is_unassigned(user_principal_name: str | None) -> bool:
    return not (user_principal_name or "").strip()
