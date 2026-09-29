"""Direct Entra directory role comparison for Tools (read-only)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.offboarding_advanced_inventory import (
    DirectoryRoleAssignmentInventory,
)
from mono365.graph.client import GraphClient
from mono365.graph.models import LiveUser
from mono365.graph.offboarding_advanced_read import discover_direct_directory_roles
from mono365.graph.role_compare_read import (
    CurrentEligibleRoleInstanceInventory,
    discover_current_eligible_directory_roles,
)

_ACTIVE_MISSING_ROLE_DEFINITION = (
    "Active role discovery returned an assignment without a role definition ID."
)


class EntraRoleState(str, Enum):
    ACTIVE = "active"
    ELIGIBLE = "eligible"


class RolePresence(str, Enum):
    MEMBER = "member"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class EntraRoleKey:
    role_definition_id: str
    state: EntraRoleState
    directory_scope_id: str
    app_scope_id: str


@dataclass(frozen=True, slots=True)
class EntraRoleMembership:
    role_definition_id: str
    display_name: str
    state: EntraRoleState
    directory_scope_id: str | None
    app_scope_id: str | None
    assignment_id: str | None = None
    schedule_id: str | None = None
    instance_id: str | None = None

    @property
    def key(self) -> EntraRoleKey:
        return entra_role_key(self)


@dataclass(frozen=True, slots=True)
class UserEntraRoleDiscovery:
    object_id: str
    display_name: str
    user_principal_name: str
    account_enabled: bool | None
    active_roles: tuple[EntraRoleMembership, ...]
    eligible_roles: tuple[EntraRoleMembership, ...]
    active_complete: bool
    eligible_complete: bool
    active_error: str | None
    eligible_error: str | None


@dataclass(frozen=True, slots=True)
class EntraRoleComparisonRow:
    key: EntraRoleKey
    display_name: str
    state: EntraRoleState
    scope_label: str
    scope_tooltip: str
    user1_present: RolePresence
    user2_present: RolePresence

    @property
    def is_common(self) -> bool:
        return (
            self.user1_present is RolePresence.MEMBER
            and self.user2_present is RolePresence.MEMBER
        )

    @property
    def is_difference(self) -> bool:
        return not self.is_common


@dataclass(frozen=True, slots=True)
class EntraRoleComparisonResult:
    user1: UserEntraRoleDiscovery
    user2: UserEntraRoleDiscovery
    rows: tuple[EntraRoleComparisonRow, ...]
    common_count: int
    only_user1_count: int
    only_user2_count: int
    active_row_count: int
    eligible_row_count: int
    active_lane_complete: bool
    eligible_lane_complete: bool
    status_messages: tuple[str, ...]


def normalize_scope_id(value: str | None) -> str:
    if not value:
        return ""
    return value.strip()


def entra_role_key(membership: EntraRoleMembership) -> EntraRoleKey:
    return EntraRoleKey(
        role_definition_id=membership.role_definition_id.casefold(),
        state=membership.state,
        directory_scope_id=normalize_scope_id(membership.directory_scope_id).casefold(),
        app_scope_id=normalize_scope_id(membership.app_scope_id).casefold(),
    )


def format_scope_label(
    directory_scope_id: str | None,
    app_scope_id: str | None,
) -> tuple[str, str]:
    directory = normalize_scope_id(directory_scope_id)
    app = normalize_scope_id(app_scope_id)
    parts: list[str] = []
    tooltip_parts: list[str] = []
    if directory == "/":
        parts.append("Tenant")
        tooltip_parts.append("directoryScopeId: /")
    elif directory.startswith("/administrativeUnits/"):
        unit_id = directory.removeprefix("/administrativeUnits/").strip("/")
        short = unit_id[:8] + "…" if len(unit_id) > 8 else unit_id
        parts.append(f"Administrative Unit · {short}" if short else "Administrative Unit")
        tooltip_parts.append(f"directoryScopeId: {directory}")
    elif directory:
        parts.append("Directory scope")
        tooltip_parts.append(f"directoryScopeId: {directory}")
    if app:
        short = app[:8] + "…" if len(app) > 8 else app
        parts.append(f"App scope · {short}")
        tooltip_parts.append(f"appScopeId: {app}")
    if not parts:
        label = "Unknown scope"
        tooltip = "Scope identifiers were not returned."
        return label, tooltip
    return " · ".join(parts), " · ".join(tooltip_parts)


def entra_role_state_label(state: EntraRoleState) -> str:
    if state is EntraRoleState.ACTIVE:
        return "Active"
    return "Eligible"


def role_presence_label(presence: RolePresence) -> str:
    if presence is RolePresence.MEMBER:
        return "Member"
    return "Missing"


def membership_from_active(item: DirectoryRoleAssignmentInventory) -> EntraRoleMembership:
    role_id = (item.role_definition_id or "").strip()
    if not role_id:
        raise ValueError(_ACTIVE_MISSING_ROLE_DEFINITION)
    return EntraRoleMembership(
        role_definition_id=role_id,
        display_name=item.display_name,
        state=EntraRoleState.ACTIVE,
        directory_scope_id=item.directory_scope_id,
        app_scope_id=item.app_scope_id,
        assignment_id=item.assignment_id,
        schedule_id=None,
        instance_id=None,
    )


def membership_from_current_eligible(
    item: CurrentEligibleRoleInstanceInventory,
) -> EntraRoleMembership:
    role_id = (item.role_definition_id or "").strip()
    if not role_id:
        raise ValueError(
            "Current PIM eligibility returned an instance without a role definition ID."
        )
    return EntraRoleMembership(
        role_definition_id=role_id,
        display_name=item.display_name,
        state=EntraRoleState.ELIGIBLE,
        directory_scope_id=item.directory_scope_id,
        app_scope_id=item.app_scope_id,
        assignment_id=None,
        schedule_id=item.role_eligibility_schedule_id,
        instance_id=item.instance_id,
    )


def build_active_memberships(
    items: tuple[DirectoryRoleAssignmentInventory, ...],
    *,
    pages_complete: bool,
    graph_error: str | None,
) -> tuple[tuple[EntraRoleMembership, ...], bool, str | None]:
    if graph_error:
        return (), False, graph_error
    if not pages_complete:
        return (), False, "Active role discovery did not complete."
    memberships: list[EntraRoleMembership] = []
    for item in items:
        role_id = (item.role_definition_id or "").strip()
        if not role_id:
            return (), False, _ACTIVE_MISSING_ROLE_DEFINITION
        memberships.append(membership_from_active(item))
    return tuple(memberships), True, None


def discovery_from_live(
    live: LiveUser,
    *,
    active_roles: tuple[EntraRoleMembership, ...],
    eligible_roles: tuple[EntraRoleMembership, ...],
    active_complete: bool,
    eligible_complete: bool,
    active_error: str | None,
    eligible_error: str | None,
) -> UserEntraRoleDiscovery:
    return UserEntraRoleDiscovery(
        object_id=live.id,
        display_name=live.display_name or "—",
        user_principal_name=live.user_principal_name or "—",
        account_enabled=live.account_enabled,
        active_roles=active_roles,
        eligible_roles=eligible_roles,
        active_complete=active_complete,
        eligible_complete=eligible_complete,
        active_error=active_error,
        eligible_error=eligible_error,
    )


def discover_user_entra_roles(
    client: GraphClient,
    live: LiveUser,
) -> UserEntraRoleDiscovery:
    active_items, active_pages_complete, active_graph_error = (
        discover_direct_directory_roles(client, live.id)
    )
    active_roles, active_complete, active_error = build_active_memberships(
        active_items,
        pages_complete=active_pages_complete,
        graph_error=active_graph_error,
    )
    eligible_items, eligible_complete, eligible_error = (
        discover_current_eligible_directory_roles(client, live.id)
    )
    eligible_roles = tuple(
        membership_from_current_eligible(item) for item in eligible_items
    )
    return discovery_from_live(
        live,
        active_roles=active_roles,
        eligible_roles=eligible_roles,
        active_complete=active_complete,
        eligible_complete=eligible_complete,
        active_error=active_error,
        eligible_error=eligible_error,
    )


def _lane_complete(discovery: UserEntraRoleDiscovery, state: EntraRoleState) -> bool:
    if state is EntraRoleState.ACTIVE:
        return discovery.active_complete and discovery.active_error is None
    return discovery.eligible_complete and discovery.eligible_error is None


def _memberships_for_lane(
    discovery: UserEntraRoleDiscovery,
    state: EntraRoleState,
    *,
    lane_complete: bool,
) -> tuple[EntraRoleMembership, ...]:
    if not lane_complete:
        return ()
    if state is EntraRoleState.ACTIVE:
        return discovery.active_roles
    return discovery.eligible_roles


def _index_memberships(
    memberships: tuple[EntraRoleMembership, ...],
) -> dict[EntraRoleKey, EntraRoleMembership]:
    indexed: dict[EntraRoleKey, EntraRoleMembership] = {}
    for membership in memberships:
        key = entra_role_key(membership)
        if key not in indexed:
            indexed[key] = membership
    return indexed


def compare_entra_roles(
    user1: UserEntraRoleDiscovery,
    user2: UserEntraRoleDiscovery,
) -> EntraRoleComparisonResult:
    if user1.object_id.casefold() == user2.object_id.casefold():
        raise ValueError("Select two different users to compare.")

    active_lane_complete = _lane_complete(user1, EntraRoleState.ACTIVE) and _lane_complete(
        user2, EntraRoleState.ACTIVE
    )
    eligible_lane_complete = _lane_complete(
        user1, EntraRoleState.ELIGIBLE
    ) and _lane_complete(user2, EntraRoleState.ELIGIBLE)

    memberships1: list[EntraRoleMembership] = []
    memberships2: list[EntraRoleMembership] = []
    for state in (EntraRoleState.ACTIVE, EntraRoleState.ELIGIBLE):
        lane_ok = (
            active_lane_complete
            if state is EntraRoleState.ACTIVE
            else eligible_lane_complete
        )
        memberships1.extend(
            _memberships_for_lane(user1, state, lane_complete=lane_ok)
        )
        memberships2.extend(
            _memberships_for_lane(user2, state, lane_complete=lane_ok)
        )

    by1 = _index_memberships(tuple(memberships1))
    by2 = _index_memberships(tuple(memberships2))
    all_keys = sorted(
        set(by1) | set(by2),
        key=lambda key: (
            (by1.get(key) or by2[key]).display_name.casefold(),
            key.state.value,
            format_scope_label(
                (by1.get(key) or by2[key]).directory_scope_id,
                (by1.get(key) or by2[key]).app_scope_id,
            )[0].casefold(),
            key.role_definition_id,
        ),
    )

    rows: list[EntraRoleComparisonRow] = []
    common = only1 = only2 = 0
    active_rows = eligible_rows = 0

    for key in all_keys:
        membership = by1.get(key) or by2[key]
        in1 = RolePresence.MEMBER if key in by1 else RolePresence.MISSING
        in2 = RolePresence.MEMBER if key in by2 else RolePresence.MISSING
        if in1 is RolePresence.MEMBER and in2 is RolePresence.MEMBER:
            common += 1
        elif in1 is RolePresence.MEMBER:
            only1 += 1
        elif in2 is RolePresence.MEMBER:
            only2 += 1
        scope_label, scope_tooltip = format_scope_label(
            membership.directory_scope_id,
            membership.app_scope_id,
        )
        rows.append(
            EntraRoleComparisonRow(
                key=key,
                display_name=membership.display_name,
                state=key.state,
                scope_label=scope_label,
                scope_tooltip=scope_tooltip,
                user1_present=in1,
                user2_present=in2,
            )
        )
        if key.state is EntraRoleState.ACTIVE:
            active_rows += 1
        else:
            eligible_rows += 1

    status_messages = _status_messages(
        user1,
        user2,
        active_lane_complete=active_lane_complete,
        eligible_lane_complete=eligible_lane_complete,
    )

    return EntraRoleComparisonResult(
        user1=user1,
        user2=user2,
        rows=tuple(rows),
        common_count=common,
        only_user1_count=only1,
        only_user2_count=only2,
        active_row_count=active_rows,
        eligible_row_count=eligible_rows,
        active_lane_complete=active_lane_complete,
        eligible_lane_complete=eligible_lane_complete,
        status_messages=status_messages,
    )


def _status_messages(
    user1: UserEntraRoleDiscovery,
    user2: UserEntraRoleDiscovery,
    *,
    active_lane_complete: bool,
    eligible_lane_complete: bool,
) -> tuple[str, ...]:
    messages: list[str] = []
    if not active_lane_complete:
        detail = _lane_failure_detail(user1, user2, EntraRoleState.ACTIVE)
        messages.append(
            "Active-role comparison incomplete: "
            + (detail or "Microsoft Graph denied directory-role discovery.")
        )
    if not eligible_lane_complete:
        detail = _lane_failure_detail(user1, user2, EntraRoleState.ELIGIBLE)
        messages.append(
            "PIM eligibility comparison unavailable or incomplete: "
            + (
                detail
                or "PIM eligibility comparison is unavailable in the current Graph session."
            )
        )
    return tuple(messages)


def _lane_failure_detail(
    user1: UserEntraRoleDiscovery,
    user2: UserEntraRoleDiscovery,
    state: EntraRoleState,
) -> str | None:
    errors: list[str] = []
    for discovery in (user1, user2):
        if state is EntraRoleState.ACTIVE:
            if discovery.active_error:
                errors.append(discovery.active_error)
            elif not discovery.active_complete:
                errors.append("Active role discovery did not complete.")
        else:
            if discovery.eligible_error:
                errors.append(discovery.eligible_error)
            elif not discovery.eligible_complete:
                errors.append("Eligible role discovery did not complete.")
    if not errors:
        return None
    return errors[0]


def filter_comparison_rows(
    rows: tuple[EntraRoleComparisonRow, ...],
    difference_filter: str,
    state_filter: str,
) -> tuple[EntraRoleComparisonRow, ...]:
    filtered = rows
    if difference_filter == "Differences":
        filtered = tuple(row for row in filtered if row.is_difference)
    elif difference_filter == "Common":
        filtered = tuple(row for row in filtered if row.is_common)
    if state_filter == "Active":
        filtered = tuple(
            row for row in filtered if row.state is EntraRoleState.ACTIVE
        )
    elif state_filter == "Eligible":
        filtered = tuple(
            row for row in filtered if row.state is EntraRoleState.ELIGIBLE
        )
    return filtered


def summary_text(result: EntraRoleComparisonResult) -> str:
    lanes_partial = not (
        result.active_lane_complete and result.eligible_lane_complete
    )
    common_label = (
        "Common (available lanes)" if lanes_partial else "Common"
    )
    active_part = (
        f"Active rows: {result.active_row_count}"
        if result.active_lane_complete
        else "Active: unavailable"
    )
    eligible_part = (
        f"Eligible rows: {result.eligible_row_count}"
        if result.eligible_lane_complete
        else "Eligible: unavailable"
    )
    return (
        f"{common_label}: {result.common_count} · "
        f"Only User 1: {result.only_user1_count} · "
        f"Only User 2: {result.only_user2_count} · "
        f"{active_part} · {eligible_part}"
    )
