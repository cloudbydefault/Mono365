"""Session-only offboarding options (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass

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
            GraphCapability.USER_REVOKE_SESSIONS,
        }
    )


def offboarding_capabilities_for_options(
    options: OffboardingOptions,
) -> frozenset[GraphCapability]:
    caps = set(base_offboarding_capabilities())
    if options.remove_direct_groups:
        caps.add(GraphCapability.GROUP_MEMBERS_READ)
        caps.add(GraphCapability.GROUP_MEMBERS_READWRITE)
    if options.remove_direct_licenses:
        caps.add(GraphCapability.LICENSE_ASSIGNMENT_READWRITE)
    return frozenset(caps)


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
