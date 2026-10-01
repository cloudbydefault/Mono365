"""Scope preview text for manage group memberships."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipManagementScope,
    GroupMembershipTargetPreview,
)


def format_target_preview_current(preview: GroupMembershipTargetPreview) -> str:
    parts: list[str] = []
    if preview.add_missing or preview.add_already_member:
        parts.append(
            f"Add: {preview.add_missing} missing · "
            f"{preview.add_already_member} already member"
        )
    if preview.remove_member or preview.remove_already_missing:
        parts.append(
            f"Remove: {preview.remove_member} member · "
            f"{preview.remove_already_missing} already missing"
        )
    if not parts:
        return "No membership changes for this user"
    return " · ".join(parts)


def format_group_management_preview_summary(
    scope: GroupMembershipManagementScope,
) -> str:
    graph_add = sum(
        1
        for item in scope.add_items
        if item.backend is GroupMembershipBackend.GRAPH
    )
    exchange_add = sum(
        1
        for item in scope.add_items
        if item.backend is GroupMembershipBackend.EXCHANGE
    )
    graph_remove = sum(
        1
        for item in scope.remove_items
        if item.backend is GroupMembershipBackend.GRAPH
    )
    exchange_remove = sum(
        1
        for item in scope.remove_items
        if item.backend is GroupMembershipBackend.EXCHANGE
    )
    lines = [
        "Manage direct group memberships",
        "",
        f"Users: {len(scope.targets)}",
        f"Add groups: {len(scope.add_items)}",
        f"Remove groups: {len(scope.remove_items)}",
        "",
        "Additions run first for all users, then removals for all users.",
        "",
    ]
    preview_by_id = {
        value.object_id.casefold(): value for value in scope.target_previews
    }
    for user in scope.targets:
        preview = preview_by_id.get(user.object_id.casefold())
        lines.append(f"{user.display_name}:")
        if preview is not None:
            lines.append(f"  Current: {format_target_preview_current(preview)}")
        lines.append(
            f"  Planned: Add {len(scope.add_items)} groups · "
            f"Remove {len(scope.remove_items)} groups"
        )
        lines.append("")
    if scope.add_items:
        lines.append("Add:")
        for item in scope.add_items:
            lines.append(f"  + {item.display_name} · {item.status_label} · {_backend(item)}")
        lines.append("")
    if scope.remove_items:
        lines.append("Remove:")
        for item in scope.remove_items:
            lines.append(f"  - {item.display_name} · {item.status_label} · {_backend(item)}")
        lines.append("")
    lines.append("Backends:")
    if graph_add or graph_remove:
        lines.append(f"  Microsoft Graph: add {graph_add}, remove {graph_remove}")
    if exchange_add or exchange_remove:
        lines.append(f"  Exchange Online: add {exchange_add}, remove {exchange_remove}")
    return "\n".join(lines)


def _backend(item) -> str:
    if item.backend is GroupMembershipBackend.EXCHANGE:
        return "Exchange Online"
    return "Microsoft Graph"
