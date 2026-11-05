"""Read-only TAP management helpers (Graph metadata + local cleanup overview)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from mono365.actions.credential_policy import tap_block_reason
from mono365.actions.tap_revocation import require_operator_identity, require_tap_revoke_graph_access
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError, GraphRequestError
from mono365.graph.models import GraphSession, LiveUser
from mono365.graph.tap_methods import (
    TapAuthenticationMethod,
    TapMethodReadError,
    list_user_tap_methods,
)
from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord


class TapDashboardTapState(str, Enum):
    NO_TAP = "no_tap"
    LOADED = "loaded"
    UNKNOWN = "unknown"
    PERMISSION_DENIED = "permission_denied"
    NETWORK_ERROR = "network_error"
    BLOCKED = "blocked"
    READ_ERROR = "read_error"


@dataclass(frozen=True, slots=True)
class TapDashboardTapSnapshot:
    state: TapDashboardTapState
    message: str | None
    method: TapAuthenticationMethod | None
    refreshed_at: datetime


def evaluate_tap_dashboard_status(
    client: GraphClient,
    user: LiveUser,
    *,
    session: GraphSession,
    now: datetime | None = None,
) -> TapDashboardTapSnapshot:
    """Load metadata-only TAP state for a verified user; never returns secrets."""

    reference = now or datetime.now(timezone.utc)
    permission = require_tap_revoke_graph_access(session)
    if permission is not None:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.PERMISSION_DENIED,
            permission,
            None,
            reference,
        )
    blocked = require_operator_identity(session)
    if blocked is not None:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.BLOCKED,
            blocked.message,
            None,
            reference,
        )
    operator = session.operator
    assert operator is not None
    block = tap_block_reason(
        user,
        operator_object_id=operator.object_id.strip(),
        target_object_id=user.id,
    )
    if block is not None:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.BLOCKED,
            block,
            None,
            reference,
        )

    try:
        methods = list_user_tap_methods(client, user.id)
    except GraphPermissionError:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.PERMISSION_DENIED,
            (
                "Microsoft Graph denied access. Confirm UserAuthMethod-TAP.ReadWrite.All "
                "and an Entra administrator role for this operator."
            ),
            None,
            reference,
        )
    except GraphNetworkError as error:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.NETWORK_ERROR,
            error.details.message or "Network error while reading Temporary Access Pass metadata.",
            None,
            reference,
        )
    except GraphNotFoundError:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.READ_ERROR,
            "User or TAP method collection was not found.",
            None,
            reference,
        )
    except GraphRequestError as error:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.READ_ERROR,
            error.details.message or "Could not read Temporary Access Pass metadata.",
            None,
            reference,
        )
    except TapMethodReadError as error:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.UNKNOWN,
            str(error),
            None,
            reference,
        )

    if not methods:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.NO_TAP,
            "No Temporary Access Pass exists for this user.",
            None,
            reference,
        )
    if len(methods) > 1:
        return TapDashboardTapSnapshot(
            TapDashboardTapState.UNKNOWN,
            (
                "Multiple Temporary Access Pass methods were returned. "
                "Resolve manually in Entra before acting on a single method."
            ),
            None,
            reference,
        )
    return TapDashboardTapSnapshot(
        TapDashboardTapState.LOADED,
        None,
        methods[0],
        reference,
    )


def tap_dashboard_state_label(state: TapDashboardTapState) -> str:
    labels = {
        TapDashboardTapState.NO_TAP: "No TAP",
        TapDashboardTapState.LOADED: "TAP present",
        TapDashboardTapState.UNKNOWN: "Unknown",
        TapDashboardTapState.PERMISSION_DENIED: "Permission denied",
        TapDashboardTapState.NETWORK_ERROR: "Network error",
        TapDashboardTapState.BLOCKED: "Blocked",
        TapDashboardTapState.READ_ERROR: "Read error",
    }
    return labels[state]


def filter_operator_cleanup_records(
    records: tuple[TapMessageCleanupRecord, ...],
    *,
    tenant_id: str,
    operator_object_id: str,
) -> tuple[TapMessageCleanupRecord, ...]:
    tenant = tenant_id.strip().casefold()
    operator = operator_object_id.strip().casefold()
    filtered: list[TapMessageCleanupRecord] = []
    for record in records:
        if record.tenant_id.casefold() != tenant:
            continue
        if record.sender_object_id.casefold() != operator:
            continue
        filtered.append(record)
    return tuple(filtered)


def partition_cleanup_for_user(
    records: tuple[TapMessageCleanupRecord, ...],
    *,
    user_object_id: str | None,
) -> tuple[tuple[TapMessageCleanupRecord, ...], tuple[TapMessageCleanupRecord, ...]]:
    """Split associated (tap_slots) vs legacy records for the dashboard tables."""

    associated: list[TapMessageCleanupRecord] = []
    legacy: list[TapMessageCleanupRecord] = []
    user_key = user_object_id.strip().casefold() if user_object_id else None
    for record in records:
        if not record.tap_slots:
            legacy.append(record)
            continue
        if user_key is None:
            associated.append(record)
            continue
        if any(slot.user_object_id.casefold() == user_key for slot in record.tap_slots):
            associated.append(record)
    return tuple(associated), tuple(legacy)


def cleanup_records_for_dashboard(
    records: tuple[TapMessageCleanupRecord, ...],
    *,
    tenant_id: str,
    operator_object_id: str,
    selected_user_object_id: str | None,
) -> tuple[tuple[TapMessageCleanupRecord, ...], tuple[TapMessageCleanupRecord, ...]]:
    scoped = filter_operator_cleanup_records(
        records,
        tenant_id=tenant_id,
        operator_object_id=operator_object_id,
    )
    return partition_cleanup_for_user(
        scoped,
        user_object_id=selected_user_object_id,
    )
