"""Non-secret offboarding preview and confirmation scope text."""

from __future__ import annotations

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import OffboardingInventory

_OFFBOARDING_ACCESS_WARNING = (
    "These changes can remove access to Microsoft 365 applications, Teams, "
    "SharePoint, and licensed services."
)


def format_offboarding_preview_summary(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
) -> str:
    removable, protected, direct, inherited = _inventory_totals(inventory)
    lines = [
        "Core:",
        "✓ Disable account",
        "✓ Revoke sessions",
        "",
        "Access cleanup:",
    ]
    if options.remove_direct_groups:
        lines.append(
            f"✓ Remove {removable} removable direct group membership"
            f"{'' if removable == 1 else 's'}"
        )
        lines.append(
            f"  {protected} protected membership"
            f"{'' if protected == 1 else 's'} will be preserved"
        )
    else:
        lines.append("— Direct group cleanup not selected")
        lines.append(f"  {removable} removable · {protected} protected discovered")
    if options.remove_direct_licenses:
        lines.append(
            f"✓ Remove {direct} directly assigned license"
            f"{'' if direct == 1 else 's'}"
        )
        lines.append(
            f"  {inherited} group-inherited license"
            f"{'' if inherited == 1 else 's'} will be preserved"
        )
    else:
        lines.append("— Direct license cleanup not selected")
        lines.append(f"  {direct} direct · {inherited} group-inherited discovered")
    direct_apps, inherited_apps, packages, direct_roles, eligible_roles = _advanced_totals(
        inventory
    )
    lines.extend(["", "Organization:"])
    if options.remove_manager:
        managers = sum(
            1
            for user in inventory.users
            if user.manager is not None and user.manager.has_manager
        )
        lines.append(f"✓ Remove {managers} manager relationship{'s' if managers != 1 else ''}")
    else:
        lines.append("— Manager cleanup not selected")
    lines.extend(["", "Application access:"])
    if options.remove_enterprise_app_assignments:
        lines.append(
            f"✓ Remove {direct_apps} direct Enterprise App assignment"
            f"{'s' if direct_apps != 1 else ''}"
        )
        lines.append(
            f"  {inherited_apps} group-inherited assignment"
            f"{'s' if inherited_apps != 1 else ''} will be preserved"
        )
    else:
        lines.append("— Enterprise App cleanup not selected")
        lines.append(
            f"  {direct_apps} direct · {inherited_apps} group-inherited discovered"
        )
    lines.extend(["", "Identity governance:"])
    if options.remove_access_package_assignments:
        lines.append(f"✓ Remove {packages} Access Package assignment{'s' if packages != 1 else ''}")
    else:
        lines.append("— Access Package cleanup not selected")
        lines.append(f"  {packages} delivered assignment{'s' if packages != 1 else ''} discovered")
    lines.extend(["", "Privileged access:"])
    if options.remove_direct_directory_roles:
        lines.append(f"✓ Remove {direct_roles} direct directory role{'s' if direct_roles != 1 else ''}")
    else:
        lines.append("— Direct directory role cleanup not selected")
        lines.append(f"  {direct_roles} direct role{'s' if direct_roles != 1 else ''} discovered")
    if options.remove_eligible_directory_roles:
        lines.append(
            f"✓ Remove {eligible_roles} eligible/PIM role assignment"
            f"{'s' if eligible_roles != 1 else ''}"
        )
    else:
        lines.append("— PIM eligibility cleanup not selected")
        lines.append(f"  {eligible_roles} eligible assignment{'s' if eligible_roles != 1 else ''} discovered")
    per_user = _per_user_scope_lines(inventory)
    if per_user:
        lines.append("")
        lines.extend(per_user)
    return "\n".join(lines)


def format_offboarding_confirmation_summary(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
) -> str:
    removable, protected, direct, inherited = _inventory_totals(inventory)
    account_count = len(inventory.users)
    member_targets, external_targets = _revoke_target_counts(inventory)
    lines = ["This will:", ""]
    lines.append(
        f"✓ Disable {account_count} account"
        f"{'' if account_count == 1 else 's'}"
    )
    lines.extend(_revoke_confirmation_lines(member_targets, external_targets))
    if options.remove_direct_groups:
        lines.append(
            f"✓ Remove {removable} direct group membership"
            f"{'' if removable == 1 else 's'}"
        )
    if options.remove_direct_licenses:
        lines.append(
            f"✓ Remove {direct} directly assigned license"
            f"{'' if direct == 1 else 's'}"
        )
    direct_apps, inherited_apps, packages, direct_roles, eligible_roles = _advanced_totals(
        inventory
    )
    if options.remove_manager:
        managers = sum(
            1
            for user in inventory.users
            if user.manager is not None and user.manager.has_manager
        )
        lines.append(
            f"✓ Remove {managers} manager relationship{'s' if managers != 1 else ''}"
        )
    if options.remove_enterprise_app_assignments:
        lines.append(
            f"✓ Remove {direct_apps} Enterprise App assignment"
            f"{'s' if direct_apps != 1 else ''}"
        )
    if options.remove_access_package_assignments:
        lines.append(f"✓ Remove {packages} Access Package assignment{'s' if packages != 1 else ''}")
    if options.remove_direct_directory_roles:
        lines.append(f"✓ Remove {direct_roles} direct directory role{'s' if direct_roles != 1 else ''}")
    if options.remove_eligible_directory_roles:
        lines.append(
            f"✓ Remove {eligible_roles} eligible/PIM role assignment"
            f"{'s' if eligible_roles != 1 else ''}"
        )
    lines.append("")
    lines.append("Preserved:")
    lines.append(
        f"{protected} protected group membership"
        f"{'' if protected == 1 else 's'}"
    )
    lines.append(
        f"{inherited} group-inherited license"
        f"{'' if inherited == 1 else 's'}"
    )
    if options.remove_direct_directory_roles or options.remove_eligible_directory_roles:
        lines.append("")
        lines.append(
            "Directory role and PIM cleanup can remove administrative access immediately."
        )
    lines.append("")
    lines.append(_OFFBOARDING_ACCESS_WARNING)
    return "\n".join(lines)


def _advanced_totals(inventory: OffboardingInventory) -> tuple[int, int, int, int, int]:
    direct_apps = sum(user.direct_enterprise_app_count for user in inventory.users)
    inherited_apps = sum(user.inherited_enterprise_app_count for user in inventory.users)
    packages = sum(len(user.access_packages) for user in inventory.users)
    direct_roles = sum(len(user.direct_directory_roles) for user in inventory.users)
    eligible = sum(len(user.eligible_directory_roles) for user in inventory.users)
    return direct_apps, inherited_apps, packages, direct_roles, eligible


def _inventory_totals(
    inventory: OffboardingInventory,
) -> tuple[int, int, int, int]:
    removable = sum(user.removable_group_count for user in inventory.users)
    protected = sum(user.protected_group_count for user in inventory.users)
    direct = sum(user.direct_license_count for user in inventory.users)
    inherited = sum(user.inherited_license_count for user in inventory.users)
    return removable, protected, direct, inherited


def _revoke_target_counts(
    inventory: OffboardingInventory,
) -> tuple[int, int]:
    member_targets = sum(1 for user in inventory.users if not user.is_external)
    external_targets = sum(1 for user in inventory.users if user.is_external)
    return member_targets, external_targets


def _revoke_confirmation_lines(member_targets: int, external_targets: int) -> list[str]:
    if member_targets and external_targets:
        return [
            f"✓ Revoke sessions for {member_targets} Member target"
            f"{'' if member_targets == 1 else 's'}",
            f"  {external_targets} external target"
            f"{'' if external_targets == 1 else 's'} skipped",
        ]
    if member_targets:
        return [
            f"✓ Revoke sessions for {member_targets} Member target"
            f"{'' if member_targets == 1 else 's'}",
        ]
    if external_targets:
        return [
            "Revoke sessions:",
            f"  {external_targets} external target"
            f"{'' if external_targets == 1 else 's'} skipped",
        ]
    return ["✓ Revoke sessions (no eligible targets)"]


def _per_user_scope_lines(inventory: OffboardingInventory) -> list[str]:
    if not inventory.users:
        return []
    if len(inventory.users) == 1:
        user = inventory.users[0]
        return [_per_user_line(user)]
    return [_per_user_line(user) for user in inventory.users]


def _per_user_line(user) -> str:
    return (
        f"{user.display_name}: "
        f"{user.removable_group_count} removable groups · "
        f"{user.protected_group_count} protected · "
        f"{user.direct_license_count} direct licenses · "
        f"{user.inherited_license_count} inherited"
    )
