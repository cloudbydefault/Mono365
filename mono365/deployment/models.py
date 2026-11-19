"""Readiness, permission, and consent result models."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ReadinessState(str, Enum):
    READY = "ready"
    MISSING = "missing"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ResourceAccessItem:
    id: str
    type: str


@dataclass(frozen=True, slots=True)
class ResourceAccessEntry:
    resource_app_id: str
    resource_access: tuple[ResourceAccessItem, ...]


@dataclass(frozen=True, slots=True)
class GraphScopeMapping:
    id: str
    value: str


@dataclass(frozen=True, slots=True)
class GraphAppRoleMapping:
    id: str
    value: str


@dataclass(frozen=True, slots=True)
class AppRoleAssignment:
    object_id: str
    principal_id: str
    resource_id: str
    app_role_id: str


@dataclass(frozen=True, slots=True)
class InspectedApplication:
    object_id: str
    app_id: str
    display_name: str | None
    required_resource_access: tuple[ResourceAccessEntry, ...]
    public_client_redirect_uris: tuple[str, ...]
    is_fallback_public_client: bool | None
    sign_in_audience: str | None = None


@dataclass(frozen=True, slots=True)
class InspectedServicePrincipal:
    object_id: str
    app_id: str
    display_name: str | None = None


@dataclass(frozen=True, slots=True)
class PermissionGrant:
    object_id: str
    client_id: str
    resource_id: str
    consent_type: str
    scope: str


@dataclass(frozen=True, slots=True)
class BootstrapInspectPayload:
    disconnected: bool
    authenticated_tenant_id: str
    account: str | None
    application: InspectedApplication | None
    graph_service_principal: InspectedServicePrincipal | None
    graph_scope_catalog: tuple[GraphScopeMapping, ...]
    service_principal: InspectedServicePrincipal | None
    permission_grants: tuple[PermissionGrant, ...]
    graph_app_role_catalog: tuple[GraphAppRoleMapping, ...] = ()
    app_role_assignments: tuple[AppRoleAssignment, ...] = ()
    http_status: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    blocked: bool = False
    block_reason: str | None = None


@dataclass(frozen=True, slots=True)
class BootstrapWritePayload:
    disconnected: bool
    authenticated_tenant_id: str
    write_acknowledged: bool
    application: InspectedApplication | None = None
    service_principal: InspectedServicePrincipal | None = None
    created_service_principal: bool = False
    permission_grants: tuple[PermissionGrant, ...] = ()
    app_role_assignments: tuple[AppRoleAssignment, ...] = ()
    http_status: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    blocked: bool = False
    block_reason: str | None = None


@dataclass(frozen=True, slots=True)
class TeamsExportAppRolePlan:
    application_object_id: str
    graph_service_principal_id: str
    service_principal_object_id: str | None
    missing_roles: tuple[str, ...]
    required_resource_access: tuple[ResourceAccessEntry, ...]
    app_role_id: str
    no_changes_required: bool


@dataclass(frozen=True, slots=True)
class TeamsExportAppConsentPlan:
    graph_service_principal_id: str
    service_principal_object_id: str | None
    app_role_id: str
    missing_roles: tuple[str, ...]
    already_complete: bool
    service_principal_present: bool


@dataclass(frozen=True, slots=True)
class TeamsExportReadiness:
    state: ReadinessState
    enabled: bool
    expected_tenant_id: str
    export_client_id: str | None
    authenticated_tenant_id: str | None
    account: str | None
    app_found: bool
    app_display_name: str | None
    application_object_id: str | None
    service_principal_present: bool
    tenant_matches: bool
    missing_app_roles: tuple[str, ...]
    missing_app_role_consent: tuple[str, ...]
    operator_message: str
    details: tuple[str, ...] = field(default_factory=tuple)
    extra_app_roles: tuple[str, ...] = ()
    extra_app_role_consent: tuple[str, ...] = ()
    auth_test_status: str | None = None

    @property
    def is_ready(self) -> bool:
        return self.state is ReadinessState.READY and self.live_export_allowed

    @property
    def live_export_allowed(self) -> bool:
        return (
            self.enabled
            and not self.extra_app_roles
            and not self.extra_app_role_consent
        )


@dataclass(frozen=True, slots=True)
class PermissionDiff:
    desired: tuple[str, ...]
    requested: tuple[str, ...]
    missing: tuple[str, ...]
    extra: tuple[str, ...]
    extra_resource_app_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConsentDiff:
    desired: tuple[str, ...]
    consented: tuple[str, ...]
    missing: tuple[str, ...]
    extra: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DesktopAuthStatus:
    localhost_redirect: bool
    public_client: bool
    redirect_uris: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConfigurePlan:
    application_object_id: str
    missing_scopes: tuple[str, ...]
    required_resource_access: tuple[ResourceAccessEntry, ...]
    public_client_redirect_uris: tuple[str, ...] | None
    is_fallback_public_client: bool | None
    no_changes_required: bool


@dataclass(frozen=True, slots=True)
class ConsentPlan:
    graph_service_principal_id: str
    existing_grant_id: str | None
    merged_scope: str
    missing_scopes: tuple[str, ...]
    already_complete: bool
    service_principal_present: bool


@dataclass(frozen=True, slots=True)
class DeploymentReadiness:
    state: ReadinessState
    expected_tenant_id: str
    client_id: str
    authenticated_tenant_id: str | None
    account: str | None
    app_found: bool
    app_display_name: str | None
    application_object_id: str | None
    service_principal_present: bool
    service_principal_object_id: str | None
    tenant_matches: bool
    desktop: DesktopAuthStatus
    permissions: PermissionDiff
    consent: ConsentDiff
    operator_message: str
    reconnect_required: bool = False
    details: tuple[str, ...] = field(default_factory=tuple)

    @property
    def permission_total(self) -> int:
        return len(self.permissions.desired)

    @property
    def permission_count(self) -> int:
        return self.permission_total - len(self.permissions.missing)

    @property
    def consent_total(self) -> int:
        return len(self.consent.desired)

    @property
    def consent_count(self) -> int:
        return self.consent_total - len(self.consent.missing)

    @property
    def is_ready(self) -> bool:
        return self.state is ReadinessState.READY
