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
    if options.remove_direct_licenses:
        caps.add(GraphCapability.LICENSE_ASSIGNMENT_READWRITE)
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


def validate_offboarding_execution(
    options: OffboardingOptions,
    inventory: OffboardingInventory | None,
) -> None:
    if inventory is None:
        raise ValueError("Offboarding inventory is missing for execution.")
    validate_offboarding_configuration(options, inventory)
    if not inventory.live_refresh_complete:
        raise ValueError("Offboarding targets were not refreshed from live Graph.")


def format_offboarding_preview_summary(options: OffboardingOptions) -> str:
    lines = [
        "Core:",
        "✓ Disable account",
        "✓ Revoke sessions",
        "Access cleanup:",
        (
            "✓ Remove direct group memberships"
            if options.remove_direct_groups
            else "— Remove direct group memberships"
        ),
        (
            "✓ Remove direct licenses"
            if options.remove_direct_licenses
            else "— Remove direct licenses"
        ),
    ]
    return "\n".join(lines)
