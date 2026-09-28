"""Scope preview text for group membership copy actions."""

from __future__ import annotations

from mono365.actions.group_membership_copy import GroupMembershipCopyScope


def format_group_copy_preview_summary(scope: GroupMembershipCopyScope) -> str:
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
        lines.append(f"  {item.display_name}")
        lines.append(f"    {item.status_label}")
    lines.extend(
        [
            "",
            "Only Graph-copyable static cloud memberships will be modified.",
            "No Exchange-managed, dynamic, synchronized, or privileged memberships are included.",
        ]
    )
    return "\n".join(lines)
