"""Bulk live Graph UPN resolution for the Resolve UPNs Tools utility."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from enum import Enum

from mono365.actions.resolution import NOT_FOUND_MESSAGE, resolve_manual_users
from mono365.actions.targets import ActionTarget
from mono365.graph.models import LiveUser
from mono365.graph.users import GraphUsers

MAX_UPN_RESOLVER_ROWS = 500


class UpnResolutionStatus(str, Enum):
    EXACT = "exact"
    ASSISTED = "assisted"
    UNRESOLVED = "unresolved"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class UpnResolutionRow:
    row_id: str
    original_input: str
    lookup_text: str
    status: UpnResolutionStatus
    object_id: str | None
    display_name: str | None
    user_principal_name: str | None
    mail: str | None
    user_type: str | None
    account_enabled: bool | None
    message: str | None


@dataclass(frozen=True, slots=True)
class UpnResolutionBatch:
    batch_id: str
    tenant_id: str
    graph_generation: int
    rows: tuple[UpnResolutionRow, ...]


class UpnResolverInputError(ValueError):
    """Invalid pasted input (e.g. too many lines)."""


def parse_upn_resolver_input(text: str) -> tuple[str, ...]:
    """One identifier per line; preserve order and duplicates; no comma splitting."""
    rows: list[str] = []
    for line in text.splitlines():
        value = line.strip()
        if value:
            rows.append(value)
    if len(rows) > MAX_UPN_RESOLVER_ROWS:
        raise UpnResolverInputError(
            f"Paste at most {MAX_UPN_RESOLVER_ROWS} non-empty lines per resolve."
        )
    return tuple(rows)


def resolve_upn_batch(
    inputs: tuple[str, ...],
    users: GraphUsers,
    *,
    tenant_id: str,
    graph_generation: int,
) -> UpnResolutionBatch:
    cache: dict[str, ActionTarget] = {}
    rows: list[UpnResolutionRow] = []
    for original in inputs:
        cache_key = original.casefold()
        if cache_key not in cache:
            cache[cache_key] = resolve_manual_users((original,), users)[0]
        rows.append(_row_from_target(str(uuid.uuid4()), original, cache[cache_key]))
    return UpnResolutionBatch(
        batch_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        graph_generation=graph_generation,
        rows=tuple(rows),
    )


def row_from_live_user(
    row_id: str,
    original_input: str,
    live: LiveUser,
    *,
    status: UpnResolutionStatus,
) -> UpnResolutionRow:
    return UpnResolutionRow(
        row_id=row_id,
        original_input=original_input,
        lookup_text=original_input,
        status=status,
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        mail=live.mail,
        user_type=live.user_type,
        account_enabled=live.account_enabled,
        message=None,
    )


def set_row_message(
    batch: UpnResolutionBatch,
    row_id: str,
    message: str,
) -> UpnResolutionBatch:
    updated: list[UpnResolutionRow] = []
    matched = False
    for row in batch.rows:
        if row.row_id != row_id:
            updated.append(row)
            continue
        matched = True
        updated.append(replace(row, message=message))
    if not matched:
        raise ValueError("Resolve UPNs row is no longer available.")
    return replace(batch, rows=tuple(updated))


def apply_assisted_live_user(
    batch: UpnResolutionBatch,
    row_id: str,
    live: LiveUser,
) -> UpnResolutionBatch:
    updated: list[UpnResolutionRow] = []
    matched = False
    for row in batch.rows:
        if row.row_id != row_id:
            updated.append(row)
            continue
        matched = True
        updated.append(
            row_from_live_user(
                row.row_id,
                row.original_input,
                live,
                status=UpnResolutionStatus.ASSISTED,
            )
        )
    if not matched:
        raise ValueError("Resolve UPNs row is no longer available.")
    return replace(batch, rows=tuple(updated))


def row_is_copyable(row: UpnResolutionRow) -> bool:
    if row.status not in {
        UpnResolutionStatus.EXACT,
        UpnResolutionStatus.ASSISTED,
    }:
        return False
    return bool((row.user_principal_name or "").strip())


def status_label(status: UpnResolutionStatus) -> str:
    if status is UpnResolutionStatus.EXACT:
        return "Exact"
    if status is UpnResolutionStatus.ASSISTED:
        return "Assisted"
    if status is UpnResolutionStatus.ERROR:
        return "Error"
    return "Needs review"


def account_label(enabled: bool | None) -> str:
    if enabled is True:
        return "Enabled"
    if enabled is False:
        return "Disabled"
    return "—"


def batch_summary_counts(rows: tuple[UpnResolutionRow, ...]) -> dict[str, int]:
    counts = {"exact": 0, "assisted": 0, "unresolved": 0, "error": 0}
    for row in rows:
        if row.status is UpnResolutionStatus.EXACT:
            counts["exact"] += 1
        elif row.status is UpnResolutionStatus.ASSISTED:
            counts["assisted"] += 1
        elif row.status is UpnResolutionStatus.ERROR:
            counts["error"] += 1
        else:
            counts["unresolved"] += 1
    return counts


def format_selected_upns(
    rows: tuple[UpnResolutionRow, ...],
    selected_row_ids: frozenset[str],
) -> str:
    lines: list[str] = []
    for row in rows:
        if row.row_id not in selected_row_ids:
            continue
        if not row_is_copyable(row):
            continue
        upn = (row.user_principal_name or "").strip()
        if upn:
            lines.append(upn)
    return "\n".join(lines)


def format_input_upn_mapping(
    rows: tuple[UpnResolutionRow, ...],
    selected_row_ids: frozenset[str],
) -> str:
    lines: list[str] = []
    for row in rows:
        if row.row_id not in selected_row_ids:
            continue
        if not row_is_copyable(row):
            continue
        upn = (row.user_principal_name or "").strip()
        if upn:
            lines.append(f"{row.original_input}\t{upn}")
    return "\n".join(lines)


def format_unresolved_inputs(rows: tuple[UpnResolutionRow, ...]) -> str:
    lines: list[str] = []
    for row in rows:
        if row.status in {UpnResolutionStatus.UNRESOLVED, UpnResolutionStatus.ERROR}:
            lines.append(row.original_input)
    return "\n".join(lines)


def filter_rows(
    rows: tuple[UpnResolutionRow, ...],
    filter_label: str,
) -> tuple[UpnResolutionRow, ...]:
    if filter_label == "All":
        return rows
    if filter_label == "Resolved":
        return tuple(r for r in rows if r.status in {UpnResolutionStatus.EXACT, UpnResolutionStatus.ASSISTED})
    if filter_label == "Exact":
        return tuple(r for r in rows if r.status is UpnResolutionStatus.EXACT)
    if filter_label == "Assisted":
        return tuple(r for r in rows if r.status is UpnResolutionStatus.ASSISTED)
    if filter_label == "Needs review":
        return tuple(r for r in rows if r.status is UpnResolutionStatus.UNRESOLVED)
    if filter_label == "Errors":
        return tuple(r for r in rows if r.status is UpnResolutionStatus.ERROR)
    return rows


def default_selected_row_ids(rows: tuple[UpnResolutionRow, ...]) -> frozenset[str]:
    return frozenset(row.row_id for row in rows if row_is_copyable(row))


def _row_from_target(row_id: str, original: str, target: ActionTarget) -> UpnResolutionRow:
    if target.is_resolved and target.live_user is not None:
        live = target.live_user
        return UpnResolutionRow(
            row_id=row_id,
            original_input=original,
            lookup_text=target.input_token or original,
            status=UpnResolutionStatus.EXACT,
            object_id=live.id,
            display_name=live.display_name,
            user_principal_name=live.user_principal_name,
            mail=live.mail,
            user_type=live.user_type,
            account_enabled=live.account_enabled,
            message=None,
        )
    message = target.resolution_error or NOT_FOUND_MESSAGE
    status = _classify_failure(message)
    return UpnResolutionRow(
        row_id=row_id,
        original_input=original,
        lookup_text=target.input_token or original,
        status=status,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=message,
    )


_UNRESOLVED_FAILURE_MESSAGES = frozenset(
    {
        NOT_FOUND_MESSAGE,
        "Multiple users matched this UPN.",
        "Multiple users matched this email address.",
        "Enter a UPN, email address, display name, or object ID.",
    }
)


def _classify_failure(message: str) -> UpnResolutionStatus:
    if message in _UNRESOLVED_FAILURE_MESSAGES:
        return UpnResolutionStatus.UNRESOLVED
    if message.startswith("Multiple live users matched this display name"):
        return UpnResolutionStatus.UNRESOLVED
    return UpnResolutionStatus.ERROR
