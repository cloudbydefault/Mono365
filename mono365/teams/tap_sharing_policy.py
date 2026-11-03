"""Tenant- and operator-bound authorization for real TAP Teams transmission."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum

from mono365.graph.models import GraphSession
from mono365.teams.tap_sharing_authorization_store import (
    TapSharingAuthorizationStore,
    TapSharingAuthorizationStoreError,
    _try_canonical_uuid,
    default_tap_sharing_authorization_store,
)

_LOCAL_OPT_IN_ENV = "MONO365_TEAMS_TAP_SHARING_APPROVED"
_TENANT_BINDING_ENV = "MONO365_TEAMS_TAP_SHARING_TENANT_ID"


class TeamsTapSharingPolicyError(RuntimeError):
    """Real TAP credential transmission is not authorized for this environment."""


class TapSharingAuthorizationSource(str, Enum):
    NONE = "none"
    PERSISTENT = "persistent"
    LEGACY_ENV = "legacy_env"


@dataclass(frozen=True, slots=True)
class TapSharingAuthorizationStatus:
    """Local workstation checks only — not evidence of organizational approval."""

    tenant_id: str
    local_operator_opt_in: bool
    tenant_binding_configured: bool
    tenant_binding_matches_session: bool
    authorized_for_real_send: bool
    summary: str
    authorization_source: TapSharingAuthorizationSource = TapSharingAuthorizationSource.NONE
    persistent_setting_enabled: bool | None = None
    explicit_revocation: bool = False
    operator_binding_matches_session: bool = False
    configuration_read_failed: bool = False


def _local_env_opt_in() -> bool:
    return os.environ.get(_LOCAL_OPT_IN_ENV, "").strip() == "1"


def _configured_env_tenant_binding() -> str:
    return os.environ.get(_TENANT_BINDING_ENV, "").strip()


def _session_operator_object_id(session: GraphSession) -> str | None:
    if session.operator is None:
        return None
    value = session.operator.object_id.strip()
    return value or None


def _canonical_operator_object_id(session: GraphSession) -> str | None:
    raw = _session_operator_object_id(session)
    if raw is None:
        return None
    return _try_canonical_uuid(raw, "operator_object_id")


def _tenant_ids_match(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


def _legacy_env_would_match_tenant(tenant_id: str) -> bool:
    if not _local_env_opt_in():
        return False
    bound_tenant = _configured_env_tenant_binding()
    if not bound_tenant:
        return False
    return _tenant_ids_match(bound_tenant, tenant_id)


def _operator_identity_required_summary() -> str:
    return (
        "Real TAP Teams sharing requires a signed-in operator with a valid Entra "
        "object ID. Sign out and sign in again, then enable TAP sharing in "
        "Settings → Teams integration."
    )


def evaluate_tap_sharing_authorization(
    session: GraphSession,
    *,
    store: TapSharingAuthorizationStore | None = None,
) -> TapSharingAuthorizationStatus:
    tenant_id = session.tenant_id.strip()
    auth_store = store or default_tap_sharing_authorization_store()

    try:
        auth_store.load_records()
    except TapSharingAuthorizationStoreError:
        return TapSharingAuthorizationStatus(
            tenant_id=tenant_id,
            local_operator_opt_in=False,
            tenant_binding_configured=False,
            tenant_binding_matches_session=False,
            authorized_for_real_send=False,
            summary=(
                "Real TAP Teams sharing is disabled because the local authorization "
                "settings could not be read safely."
            ),
            configuration_read_failed=True,
        )

    operator_uuid = _canonical_operator_object_id(session)
    if operator_uuid is None:
        env_tenant = _configured_env_tenant_binding()
        tenant_binding_configured = bool(env_tenant)
        tenant_matches = tenant_binding_configured and _tenant_ids_match(
            env_tenant,
            tenant_id,
        )
        return TapSharingAuthorizationStatus(
            tenant_id=tenant_id,
            local_operator_opt_in=_local_env_opt_in(),
            tenant_binding_configured=tenant_binding_configured,
            tenant_binding_matches_session=tenant_matches,
            authorized_for_real_send=False,
            authorization_source=TapSharingAuthorizationSource.NONE,
            summary=_operator_identity_required_summary(),
        )

    record = auth_store.get_record(
        tenant_id=tenant_id,
        operator_object_id=operator_uuid,
    )

    if record is not None and not record.enabled:
        return TapSharingAuthorizationStatus(
            tenant_id=tenant_id,
            local_operator_opt_in=False,
            tenant_binding_configured=True,
            tenant_binding_matches_session=True,
            operator_binding_matches_session=True,
            authorized_for_real_send=False,
            authorization_source=TapSharingAuthorizationSource.NONE,
            persistent_setting_enabled=False,
            explicit_revocation=True,
            summary=(
                "Real TAP Teams sharing is disabled in Settings for this tenant and "
                "signed-in operator. Re-enable it in Settings → Teams integration when "
                "you are ready. Legacy environment variables cannot override this choice."
            ),
        )

    if record is not None and record.enabled:
        return TapSharingAuthorizationStatus(
            tenant_id=tenant_id,
            local_operator_opt_in=True,
            tenant_binding_configured=True,
            tenant_binding_matches_session=True,
            operator_binding_matches_session=True,
            authorized_for_real_send=True,
            authorization_source=TapSharingAuthorizationSource.PERSISTENT,
            persistent_setting_enabled=True,
            summary=(
                "Teams TAP sharing is enabled in Settings for this tenant and "
                "signed-in operator. This local choice does not by itself prove "
                "organizational security approval."
            ),
        )

    env_tenant = _configured_env_tenant_binding()
    tenant_binding_configured = bool(env_tenant)
    tenant_matches = tenant_binding_configured and _tenant_ids_match(env_tenant, tenant_id)
    legacy = _legacy_env_would_match_tenant(tenant_id)

    if legacy:
        return TapSharingAuthorizationStatus(
            tenant_id=tenant_id,
            local_operator_opt_in=True,
            tenant_binding_configured=tenant_binding_configured,
            tenant_binding_matches_session=tenant_matches,
            operator_binding_matches_session=True,
            authorized_for_real_send=True,
            authorization_source=TapSharingAuthorizationSource.LEGACY_ENV,
            persistent_setting_enabled=None,
            summary=(
                "Legacy workstation environment variables authorize real TAP Teams "
                f"sharing for this tenant ({_LOCAL_OPT_IN_ENV} and "
                f"{_TENANT_BINDING_ENV}). Prefer enabling the setting in "
                "Settings → Teams integration so operators are not required to use "
                "Terminal exports."
            ),
        )

    if _local_env_opt_in() and not tenant_binding_configured:
        summary = (
            "Legacy local opt-in is present, but no tenant binding is configured. "
            f"Set {_TENANT_BINDING_ENV} to the authorized Entra tenant ID, or enable "
            "TAP sharing in Settings → Teams integration."
        )
    elif _local_env_opt_in() and not tenant_matches:
        summary = (
            "The signed-in Graph tenant does not match the legacy TAP sharing tenant "
            f"binding ({_TENANT_BINDING_ENV})."
        )
    else:
        summary = (
            "Real TAP Teams sharing is disabled. Enable it in Settings → "
            "Teams integration for this tenant and signed-in operator."
        )

    return TapSharingAuthorizationStatus(
        tenant_id=tenant_id,
        local_operator_opt_in=_local_env_opt_in(),
        tenant_binding_configured=tenant_binding_configured,
        tenant_binding_matches_session=tenant_matches,
        authorized_for_real_send=False,
        authorization_source=TapSharingAuthorizationSource.NONE,
        persistent_setting_enabled=None,
        summary=summary,
    )


def real_tap_teams_transmission_allowed(
    session: GraphSession,
    *,
    store: TapSharingAuthorizationStore | None = None,
) -> bool:
    return evaluate_tap_sharing_authorization(session, store=store).authorized_for_real_send


def require_real_tap_teams_transmission_allowed(
    session: GraphSession,
    *,
    store: TapSharingAuthorizationStore | None = None,
) -> None:
    status = evaluate_tap_sharing_authorization(session, store=store)
    if not status.authorized_for_real_send:
        raise TeamsTapSharingPolicyError(status.summary)
