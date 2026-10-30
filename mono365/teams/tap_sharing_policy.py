"""Tenant-bound authorization model for real TAP Teams transmission (Checkpoint B)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from mono365.graph.models import GraphSession

_LOCAL_OPT_IN_ENV = "MONO365_TEAMS_TAP_SHARING_APPROVED"
_TENANT_BINDING_ENV = "MONO365_TEAMS_TAP_SHARING_TENANT_ID"


class TeamsTapSharingPolicyError(RuntimeError):
    """Real TAP credential transmission is not authorized for this environment."""


@dataclass(frozen=True, slots=True)
class TapSharingAuthorizationStatus:
    """Local workstation checks only — not evidence of organizational approval."""

    tenant_id: str
    local_operator_opt_in: bool
    tenant_binding_configured: bool
    tenant_binding_matches_session: bool
    authorized_for_real_send: bool
    summary: str


def _local_operator_opt_in() -> bool:
    return os.environ.get(_LOCAL_OPT_IN_ENV, "").strip() == "1"


def _configured_tenant_binding() -> str:
    return os.environ.get(_TENANT_BINDING_ENV, "").strip()


def evaluate_tap_sharing_authorization(session: GraphSession) -> TapSharingAuthorizationStatus:
    tenant_id = session.tenant_id.strip()
    local_opt_in = _local_operator_opt_in()
    bound_tenant = _configured_tenant_binding()
    tenant_binding_configured = bool(bound_tenant)
    tenant_matches = (
        tenant_binding_configured
        and bound_tenant.casefold() == tenant_id.casefold()
    )
    if not local_opt_in:
        summary = (
            "Real TAP Teams sharing is disabled on this workstation. "
            f"{_LOCAL_OPT_IN_ENV}=1 is only a local operator opt-in switch and does "
            "not by itself prove organizational approval."
        )
        authorized = False
    elif not tenant_binding_configured:
        summary = (
            "Local opt-in is present, but no tenant binding is configured. Set "
            f"{_TENANT_BINDING_ENV} to the Entra tenant ID authorized for TAP sharing."
        )
        authorized = False
    elif not tenant_matches:
        summary = (
            "The signed-in Graph tenant does not match the configured TAP sharing "
            f"tenant binding ({_TENANT_BINDING_ENV})."
        )
        authorized = False
    else:
        summary = (
            "Workstation-only prerequisites are satisfied: local operator opt-in "
            f"({_LOCAL_OPT_IN_ENV}) and tenant binding ({_TENANT_BINDING_ENV}) match "
            "this signed-in tenant. Matching these environment variables is not "
            "organizational security authorization. Explicit approval from your "
            "organization is still required before any production TAP transmission."
        )
        authorized = True
    return TapSharingAuthorizationStatus(
        tenant_id=tenant_id,
        local_operator_opt_in=local_opt_in,
        tenant_binding_configured=tenant_binding_configured,
        tenant_binding_matches_session=tenant_matches,
        authorized_for_real_send=authorized,
        summary=summary,
    )


def real_tap_teams_transmission_allowed(session: GraphSession) -> bool:
    return evaluate_tap_sharing_authorization(session).authorized_for_real_send


def require_real_tap_teams_transmission_allowed(session: GraphSession) -> None:
    status = evaluate_tap_sharing_authorization(session)
    if not status.authorized_for_real_send:
        raise TeamsTapSharingPolicyError(status.summary)
