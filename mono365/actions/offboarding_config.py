"""Session-only offboarding options (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.offboarding_inventory import OffboardingInventory
from mono365.graph.capabilities import GraphCapability


@dataclass(frozen=True, slots=True)
class OffboardingOptions:
    disable_account: bool = True
    revoke_sessions: bool = True
    remove_direct_groups: bool = False
    remove_direct_licenses: bool = False
    remove_manager: bool = False
    remove_enterprise_app_assignments: bool = False
    remove_access_package_assignments: bool = False
    remove_direct_directory_roles: bool = False
    remove_eligible_directory_roles: bool = False


def default_offboarding_options() -> OffboardingOptions:
    return OffboardingOptions()


def base_offboarding_capabilities() -> frozenset[GraphCapability]:
    return frozenset(
        {
            GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
            GraphCapability.USERS_READ,
        }
    )


def offboarding_core_capabilities(
    inventory: OffboardingInventory,
) -> frozenset[GraphCapability]:
    caps = set(base_offboarding_capabilities())
    if any(not user.is_external for user in inventory.users):
        caps.add(GraphCapability.USER_REVOKE_SESSIONS)
    return frozenset(caps)


def offboarding_capabilities_for_options(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability] | None = None,
) -> frozenset[GraphCapability]:
    caps = set(offboarding_core_capabilities(inventory))
    if options.remove_direct_groups:
        caps.update(
            {
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            }
        )
        from mono365.actions.offboarding_group_scope import resolve_group_execution_scope

        scope = resolve_group_execution_scope(options, inventory, granted)
        from mono365.actions.offboarding_group_scope import GroupRemovalKind

        if any(item.kind is GroupRemovalKind.ROLE_ASSIGNABLE for item in scope.removals):
            caps.add(GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE)
    if options.remove_direct_licenses:
        caps.add(GraphCapability.LICENSE_ASSIGNMENT_READWRITE)
    if options.remove_manager:
        caps.add(GraphCapability.USER_MANAGER_READWRITE)
    if options.remove_enterprise_app_assignments:
        caps.add(GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE)
    if options.remove_access_package_assignments:
        caps.add(GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE)
    if options.remove_direct_directory_roles:
        caps.add(GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE)
    if options.remove_eligible_directory_roles:
        caps.add(GraphCapability.ROLE_ELIGIBILITY_READWRITE)
    return frozenset(caps)


def validate_offboarding_configuration(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
) -> None:
    if options.remove_direct_groups and not inventory.groups_cleanup_allowed():
        raise ValueError(
            "Group discovery or metadata is incomplete; group cleanup cannot be selected."
        )
    if options.remove_direct_licenses and not inventory.licenses_cleanup_allowed():
        raise ValueError(
            "License discovery is incomplete; license cleanup cannot be selected."
        )
    if options.remove_manager and not inventory.manager_cleanup_allowed():
        raise ValueError("Manager discovery is incomplete; manager cleanup cannot be selected.")
    if options.remove_enterprise_app_assignments and not inventory.enterprise_apps_cleanup_allowed():
        raise ValueError(
            "Enterprise app discovery is incomplete; app cleanup cannot be selected."
        )
    if options.remove_access_package_assignments and not inventory.access_packages_cleanup_allowed():
        raise ValueError(
            "Access Package discovery is incomplete; package cleanup cannot be selected."
        )
    if options.remove_direct_directory_roles and not inventory.direct_roles_cleanup_allowed():
        raise ValueError(
            "Directory role discovery is incomplete; role cleanup cannot be selected."
        )
    if options.remove_eligible_directory_roles and not inventory.eligible_roles_cleanup_allowed():
        raise ValueError(
            "PIM eligibility discovery is incomplete; eligibility cleanup cannot be selected."
        )


def validate_offboarding_execution(
    options: OffboardingOptions,
    inventory: OffboardingInventory | None,
) -> None:
    if inventory is None:
        raise ValueError("Offboarding inventory is missing for execution.")
    validate_offboarding_configuration(options, inventory)
    if not inventory.live_refresh_complete:
        raise ValueError("Offboarding targets were not refreshed from live Graph.")


def format_offboarding_preview_summary(
    options: OffboardingOptions,
    inventory: OffboardingInventory,
    granted: frozenset[GraphCapability] | None = None,
    exchange_connected: bool = False,
) -> str:
    from mono365.actions.offboarding_preview import format_offboarding_preview_summary as _format

    return _format(
        options,
        inventory,
        granted=granted,
        exchange_connected=exchange_connected,
    )
