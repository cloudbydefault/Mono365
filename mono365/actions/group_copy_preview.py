"""Scope preview text for group membership copy actions."""

from __future__ import annotations

from mono365.actions.group_membership_copy import (
    GroupMembershipCopyBackend,
    GroupMembershipCopyScope,
)


def format_group_copy_preview_summary(scope: GroupMembershipCopyScope) -> str:
    graph_count = sum(
        1 for item in scope.groups if item.backend is GroupMembershipCopyBackend.GRAPH
    )
    exchange_count = sum(
        1 for item in scope.groups if item.backend is GroupMembershipCopyBackend.EXCHANGE
    )
    lines = [
        "Copy direct group memberships",
        "",
        "Source:",
        f"  {scope.source_display_name}",
        f"  {scope.source_user_principal_name}",
        "",
        "Target:",
        f"  {scope.target_display_name}",
        f"  {scope.target_user_principal_name}",
        "",
        f"Selected groups: {len(scope.groups)}",
        "",
    ]
    for item in scope.groups:
        backend_label = _backend_preview_label(item)
        lines.append(f"  {item.display_name}")
        lines.append(f"    {item.status_label} · {backend_label}")
    lines.append("")
    lines.append("Backends:")
    if graph_count:
        lines.append(f"  Microsoft Graph: {graph_count}")
    if exchange_count:
        lines.append(f"  Exchange Online: {exchange_count}")
    lines.extend(
        [
            "",
            "Dynamic, synchronized, unsupported, and privileged memberships are excluded.",
        ]
    )
    return "\n".join(lines)


def _backend_preview_label(item) -> str:
    if item.backend is GroupMembershipCopyBackend.EXCHANGE:
        return "Exchange Online"
    return "Microsoft Graph"
