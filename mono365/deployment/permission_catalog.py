"""Desired delegated Graph scopes and merge helpers for the App Registration."""

from __future__ import annotations

from mono365.graph.capabilities import deployment_graph_scopes

from mono365.deployment.models import (
    ConsentDiff,
    GraphScopeMapping,
    PermissionDiff,
    PermissionGrant,
    ResourceAccessEntry,
    ResourceAccessItem,
)

MICROSOFT_GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
LOCALHOST_REDIRECT_URI = "http://localhost"
BOOTSTRAP_SCOPE_APPLICATION_READ_ALL = "Application.Read.All"
BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL = "Application.ReadWrite.All"
BOOTSTRAP_SCOPE_DIRECTORY_READ_ALL = "Directory.Read.All"
BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL = (
    "DelegatedPermissionGrant.ReadWrite.All"
)
BOOTSTRAP_SCOPE_APP_ROLE_ASSIGNMENT_READWRITE_ALL = (
    "AppRoleAssignment.ReadWrite.All"
)
BOOTSTRAP_MANAGEMENT_SCOPES = (
    BOOTSTRAP_SCOPE_APPLICATION_READ_ALL,
    BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL,
    BOOTSTRAP_SCOPE_DIRECTORY_READ_ALL,
    BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL,
)
CONSENT_TYPE_ALL_PRINCIPALS = "AllPrincipals"


def bootstrap_scopes_for_operation(
    operation: str,
    *,
    create_service_principal: bool = False,
) -> tuple[str, ...]:
    """Least-privilege Graph PowerShell scopes for a Deployment Assistant operation."""

    if operation == "inspect":
        return (
            BOOTSTRAP_SCOPE_APPLICATION_READ_ALL,
            BOOTSTRAP_SCOPE_DIRECTORY_READ_ALL,
        )
    if operation == "configure_permissions":
        return (
            BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL,
            BOOTSTRAP_SCOPE_DIRECTORY_READ_ALL,
        )
    if operation == "grant_consent":
        scopes = [
            BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL,
            BOOTSTRAP_SCOPE_APPLICATION_READ_ALL,
        ]
        if create_service_principal:
            scopes.append(BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL)
        return tuple(scopes)
    if operation == "grant_app_role":
        scopes = [
            BOOTSTRAP_SCOPE_APP_ROLE_ASSIGNMENT_READWRITE_ALL,
            BOOTSTRAP_SCOPE_APPLICATION_READ_ALL,
        ]
        if create_service_principal:
            scopes.append(BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL)
        return tuple(scopes)
    raise ValueError(f"Unknown bootstrap operation: {operation}")


def desired_delegated_scopes() -> tuple[str, ...]:
    return deployment_graph_scopes()


def assert_runtime_excludes_bootstrap_scopes() -> None:
    desired = {scope.casefold() for scope in desired_delegated_scopes()}
    for scope in BOOTSTRAP_MANAGEMENT_SCOPES:
        if scope.casefold() in desired:
            raise RuntimeError(
                f"Runtime Mono365 app must not request bootstrap scope {scope}."
            )


def scope_id_by_value(catalog: tuple[GraphScopeMapping, ...]) -> dict[str, str]:
    return {item.value.casefold(): item.id for item in catalog}


def value_by_scope_id(catalog: tuple[GraphScopeMapping, ...]) -> dict[str, str]:
    return {item.id.casefold(): item.value for item in catalog}


def graph_delegated_values(
    entries: tuple[ResourceAccessEntry, ...],
    catalog: tuple[GraphScopeMapping, ...],
) -> tuple[str, ...]:
    lookup = value_by_scope_id(catalog)
    values: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.resource_app_id.casefold() != MICROSOFT_GRAPH_APP_ID.casefold():
            continue
        for item in entry.resource_access:
            if item.type.casefold() != "scope":
                continue
            value = lookup.get(item.id.casefold())
            if value is None:
                continue
            key = value.casefold()
            if key in seen:
                continue
            seen.add(key)
            values.append(value)
    return tuple(values)


def extra_resource_app_ids(entries: tuple[ResourceAccessEntry, ...]) -> tuple[str, ...]:
    extras: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        app_id = entry.resource_app_id.strip()
        if app_id.casefold() == MICROSOFT_GRAPH_APP_ID.casefold():
            continue
        key = app_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        extras.append(app_id)
    return tuple(extras)


def extra_graph_scope_values(
    requested: tuple[str, ...],
    desired: tuple[str, ...],
) -> tuple[str, ...]:
    wanted = {scope.casefold() for scope in desired}
    extras: list[str] = []
    seen: set[str] = set()
    for scope in requested:
        key = scope.casefold()
        if key in wanted or key in seen:
            continue
        seen.add(key)
        extras.append(scope)
    return tuple(extras)


def missing_scopes(desired: tuple[str, ...], present: tuple[str, ...]) -> tuple[str, ...]:
    have = {scope.casefold() for scope in present}
    return tuple(scope for scope in desired if scope.casefold() not in have)


def permission_diff(
    *,
    entries: tuple[ResourceAccessEntry, ...],
    catalog: tuple[GraphScopeMapping, ...],
    desired: tuple[str, ...] | None = None,
) -> PermissionDiff:
    wanted = desired if desired is not None else desired_delegated_scopes()
    requested = graph_delegated_values(entries, catalog)
    return PermissionDiff(
        desired=wanted,
        requested=requested,
        missing=missing_scopes(wanted, requested),
        extra=extra_graph_scope_values(requested, wanted),
        extra_resource_app_ids=extra_resource_app_ids(entries),
    )


def split_grant_scopes(scope: str | None) -> tuple[str, ...]:
    if not scope:
        return ()
    values: list[str] = []
    seen: set[str] = set()
    for part in scope.split():
        item = part.strip()
        if not item:
            continue
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        values.append(item)
    return tuple(values)


def consent_diff(
    grants: tuple[PermissionGrant, ...],
    *,
    graph_service_principal_id: str | None,
    desired: tuple[str, ...] | None = None,
) -> ConsentDiff:
    wanted = desired if desired is not None else desired_delegated_scopes()
    consented: list[str] = []
    seen: set[str] = set()
    for grant in grants:
        if grant.consent_type.casefold() != CONSENT_TYPE_ALL_PRINCIPALS.casefold():
            continue
        if graph_service_principal_id and grant.resource_id.casefold() != (
            graph_service_principal_id.casefold()
        ):
            continue
        for scope in split_grant_scopes(grant.scope):
            key = scope.casefold()
            if key in seen:
                continue
            seen.add(key)
            consented.append(scope)
    present = tuple(consented)
    return ConsentDiff(
        desired=wanted,
        consented=present,
        missing=missing_scopes(wanted, present),
        extra=extra_graph_scope_values(present, wanted),
    )


def merge_required_resource_access(
    existing: tuple[ResourceAccessEntry, ...],
    *,
    catalog: tuple[GraphScopeMapping, ...],
    missing: tuple[str, ...],
) -> tuple[ResourceAccessEntry, ...]:
    """Append only missing Graph delegated scopes; preserve everything else."""

    ids = scope_id_by_value(catalog)
    additions: list[ResourceAccessItem] = []
    for scope in missing:
        scope_id = ids.get(scope.casefold())
        if scope_id is None:
            raise KeyError(scope)
        additions.append(ResourceAccessItem(id=scope_id, type="Scope"))

    merged: list[ResourceAccessEntry] = []
    graph_seen = False
    for entry in existing:
        if entry.resource_app_id.casefold() != MICROSOFT_GRAPH_APP_ID.casefold():
            merged.append(entry)
            continue
        graph_seen = True
        existing_ids = {item.id.casefold() for item in entry.resource_access}
        extra_items = tuple(
            item for item in additions if item.id.casefold() not in existing_ids
        )
        merged.append(
            ResourceAccessEntry(
                resource_app_id=entry.resource_app_id,
                resource_access=entry.resource_access + extra_items,
            )
        )
    if not graph_seen:
        merged.append(
            ResourceAccessEntry(
                resource_app_id=MICROSOFT_GRAPH_APP_ID,
                resource_access=tuple(additions),
            )
        )
    return tuple(merged)


def merge_redirect_uris(
    existing: tuple[str, ...],
    required: str = LOCALHOST_REDIRECT_URI,
) -> tuple[str, ...]:
    if any(uri.rstrip("/") == required.rstrip("/") for uri in existing):
        if required in existing:
            return existing
        return existing + (required,)
    return existing + (required,)


def has_localhost_redirect(uris: tuple[str, ...]) -> bool:
    wanted = LOCALHOST_REDIRECT_URI.rstrip("/").casefold()
    return any(uri.strip().rstrip("/").casefold() == wanted for uri in uris)


def merge_consent_scope(
    existing: tuple[str, ...],
    desired: tuple[str, ...],
) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for scope in existing + desired:
        key = scope.casefold()
        if not scope or key in seen:
            continue
        seen.add(key)
        ordered.append(scope)
    return " ".join(ordered)


def all_principals_grant(
    grants: tuple[PermissionGrant, ...],
    *,
    graph_service_principal_id: str,
) -> PermissionGrant | None:
    for grant in grants:
        if grant.consent_type.casefold() != CONSENT_TYPE_ALL_PRINCIPALS.casefold():
            continue
        if grant.resource_id.casefold() == graph_service_principal_id.casefold():
            return grant
    return None
