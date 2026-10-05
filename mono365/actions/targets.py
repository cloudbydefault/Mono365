"""Source-neutral action targets independent of snapshot provenance."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice, LiveUser
from mono365.targets.models import TargetIdentity


class ActionTargetOrigin(str, Enum):
    SNAPSHOT = "snapshot"
    MANUAL_LIVE = "manual_live"
    ASSISTED_LIVE = "assisted_live"
    TOOL_LIVE = "tool_live"


@dataclass(frozen=True, slots=True)
class ActionTarget:
    """Resolved or unresolved user or device target for an operational action."""

    target_type: str
    object_id: str | None
    display_name: str | None
    user_principal_name: str | None
    origin: ActionTargetOrigin
    snapshot_target: TargetIdentity | None = None
    live_user: LiveUser | None = None
    input_token: str | None = None
    resolution_error: str | None = None
    serial_number: str | None = None
    device_name: str | None = None
    live_device: LiveAutopilotDevice | LiveManagedDevice | None = None
    exchange_mailbox_identity: str | None = None
    exchange_delegate_identity: str | None = None
    exchange_delegate_display_name: str | None = None
    exchange_permission_kind: str | None = None

    @property
    def is_resolved(self) -> bool:
        if self.resolution_error is not None:
            return False
        if self.target_type == "device":
            return self.object_id is not None and self.live_device is not None
        if self.target_type == "exchange_permission":
            return (
                self.exchange_mailbox_identity is not None
                and self.exchange_delegate_identity is not None
                and self.exchange_permission_kind is not None
            )
        if self.target_type == "exchange_group_membership":
            return (
                self.exchange_mailbox_identity is not None
                and self.exchange_delegate_identity is not None
                and self.object_id is not None
            )
        return self.live_user is not None and self.object_id is not None
