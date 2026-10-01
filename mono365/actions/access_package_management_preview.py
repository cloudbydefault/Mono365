"""Scope preview text for manage access packages."""

from __future__ import annotations

from mono365.actions.access_package_management import (
    AccessPackageManagementScope,
    AccessPackageTargetPreview,
)


def format_target_preview_current(preview: AccessPackageTargetPreview) -> str:
    parts: list[str] = []
    if preview.assign_missing or preview.assign_already_assigned:
        parts.append(
            f"Assign: {preview.assign_missing} missing · "
            f"{preview.assign_already_assigned} already assigned"
        )
    if preview.remove_assigned or preview.remove_already_absent:
        parts.append(
            f"Remove: {preview.remove_assigned} assigned · "
            f"{preview.remove_already_absent} already absent"
        )
    if not parts:
        return "No access package changes for this user"
    return " · ".join(parts)


def format_access_package_management_preview_summary(
    scope: AccessPackageManagementScope,
) -> str:
    lines = [
        "Manage Access Packages",
        "",
        f"Users: {len(scope.targets)}",
        f"Assign packages: {len(scope.assign_items)}",
        f"Remove packages: {len(scope.remove_items)}",
        "",
        "Assignments run first for all users, then removals.",
        "",
    ]
    preview_by_id = {
        value.object_id.casefold(): value for value in scope.target_previews
    }
    for user in scope.targets:
        preview = preview_by_id.get(user.object_id.casefold())
        lines.append(user.display_name)
        if preview is not None:
            lines.append(f"  {format_target_preview_current(preview)}")
        lines.append("")
    if scope.assign_items:
        lines.append("Assign:")
        for item in scope.assign_items:
            expiration = item.policy_expiration_summary or "No expiration"
            lines.append(f"+ {item.display_name}")
            lines.append(f"  Policy: {item.policy_display_name}")
            lines.append(f"  Expiration: {expiration}")
        lines.append("")
    if scope.remove_items:
        lines.append("Remove:")
        for item in scope.remove_items:
            lines.append(f"- {item.display_name}")
        lines.append("")
    return "\n".join(lines).rstrip()
