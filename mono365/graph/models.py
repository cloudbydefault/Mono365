"""Non-secret Graph configuration, session, live entity, and resolution models."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Mapping
from uuid import UUID

from mono365.graph.auth_mode import AuthProvider, GraphAuthMode, allows_production_actions
from mono365.graph.capabilities import GraphCapability
from mono365.targets.models import TargetIdentity


class GraphConnectionState(str, Enum):
    NOT_CONFIGURED = "not_configured"
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    PERMISSION_LIMITED = "permission_limited"
    WRONG_TENANT = "wrong_tenant"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class GraphConfiguration:
    tenant_id: str
    client_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", _canonical_uuid(self.tenant_id, "tenant"))
        object.__setattr__(self, "client_id", _canonical_uuid(self.client_id, "client"))

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}"


@dataclass(frozen=True, slots=True)
class OperatorIdentity:
    object_id: str
    display_name: str | None
    user_principal_name: str | None
    mail: str | None


@dataclass(frozen=True, slots=True)
class GraphSession:
    tenant_id: str
    account_name: str | None
    username: str | None
    home_account_id: str | None
    granted_capabilities: frozenset[GraphCapability]
    connected_at: datetime
    operator: OperatorIdentity | None = None
    auth_provider: AuthProvider = AuthProvider.DEPLOYMENT

    def has(self, capability: GraphCapability) -> bool:
        return capability in self.granted_capabilities

    @property
    def allows_production_actions(self) -> bool:
        return allows_production_actions(self.auth_provider)


@dataclass(frozen=True, slots=True)
class GraphConnection:
    state: GraphConnectionState
    configured_tenant_id: str | None = None
    session: GraphSession | None = None
    safe_message: str | None = None
    auth_mode: GraphAuthMode = GraphAuthMode.DEPLOYMENT


@dataclass(frozen=True, slots=True)
class LiveUser:
    id: str
    display_name: str | None
    user_principal_name: str | None
    mail: str | None
    account_enabled: bool | None
    user_type: str | None
    external_user_state: str | None = None
    on_premises_sync_enabled: bool | None = None
    department: str | None = None
    company_name: str | None = None
    job_title: str | None = None


@dataclass(frozen=True, slots=True)
class LiveDirectoryDevice:
    id: str
    device_id: str | None
    display_name: str | None
    operating_system: str | None


@dataclass(frozen=True, slots=True)
class LiveManagedDevice:
    id: str
    device_name: str | None
    azure_ad_device_id: str | None
    serial_number: str | None
    user_principal_name: str | None
    operating_system: str | None
    compliance_state: str | None
    owner_type: str | None
    last_sync: str | None
    managed_device_name: str | None = None
    model: str | None = None
    manufacturer: str | None = None
    os_version: str | None = None
    enrolled_date_time: str | None = None
    management_state: str | None = None
    management_agent: str | None = None
    device_enrollment_type: str | None = None
    azure_ad_registered: bool | None = None
    user_id: str | None = None


@dataclass(frozen=True, slots=True)
class LiveAutopilotDevice:
    id: str
    serial_number: str | None
    group_tag: str | None
    azure_ad_device_id: str | None
    managed_device_id: str | None = None
    display_name: str | None = None
    user_principal_name: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    enrollment_state: str | None = None
    addressable_user_name: str | None = None
    last_contacted_date_time: str | None = None


class ResolutionStatus(str, Enum):
    UNRESOLVED = "unresolved"
    VERIFIED = "verified"
    VERIFIED_CHANGED = "verified_changed"
    PARTIALLY_VERIFIED = "partially_verified"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    CONFLICT = "conflict"
    INSUFFICIENT_IDENTITY = "insufficient_identity"
    PERMISSION_MISSING = "permission_missing"
    NOT_CONNECTED = "not_connected"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ResolutionCheck:
    name: str
    passed: bool | None
    message: str
    source: str


@dataclass(frozen=True, slots=True)
class LiveTargetResolution:
    target: TargetIdentity
    status: ResolutionStatus
    tenant_id: str | None
    resolved_at: datetime
    checks: tuple[ResolutionCheck, ...] = ()
    evidence: Mapping[str, Any] | None = None
    warnings: tuple[str, ...] = ()
    safe_error: str | None = None
    required_capabilities: frozenset[GraphCapability] = frozenset()
    missing_capabilities: frozenset[GraphCapability] = frozenset()

    @property
    def eligible_for_future_action(self) -> bool:
        return self.status in {
            ResolutionStatus.VERIFIED,
            ResolutionStatus.VERIFIED_CHANGED,
        }

    def eligible_for_future_action_with_session(
        self,
        session: GraphSession | None,
    ) -> bool:
        if session is None or not session.allows_production_actions:
            return False
        return self.eligible_for_future_action


def _canonical_uuid(value: str, label: str) -> str:
    try:
        return str(UUID(value.strip()))
    except (ValueError, AttributeError) as error:
        raise ValueError(f"Graph {label} ID must be a GUID") from error
