"""Exchange preserved/targeted count tests."""

from __future__ import annotations

from dataclasses import replace

from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_group_scope import (
    format_group_checkbox_counts,
    targeted_group_totals,
)
from mono365.actions.offboarding_inventory import (
    ExchangeGroupKind,
    GroupMembershipAction,
    GroupMembershipInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_group_scope import build_group_execution_scope

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _user_with_exchange_groups() -> OffboardingUserInventory:
    verified = GroupMembershipInventory(
        group_id="g-verified",
        display_name="Verified DL",
        action=GroupMembershipAction.PROTECTED,
        exchange_managed=True,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_verified=True,
    )
    failed = GroupMembershipInventory(
        group_id="g-failed",
        display_name="Failed DL",
        action=GroupMembershipAction.PROTECTED,
        exchange_managed=True,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_verified=False,
    )
    return OffboardingUserInventory(
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@contoso.com",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=(verified, failed),
        licenses=(),
    )


def test_preserved_count_when_one_verification_failed() -> None:
    options = OffboardingOptions(remove_direct_groups=True)
    base = OffboardingInventory(users=(_user_with_exchange_groups(),))
    scope = build_group_execution_scope(
        options,
        base,
        frozenset(),
        exchange_cleanup_available=True,
        frozen_tenant_id="tenant",
    )
    inventory = replace(base, group_execution_scope=scope)
    std, exchange_rm, _, _, other_preserved = targeted_group_totals(
        options, inventory, frozenset()
    )
    assert exchange_rm == 1
    assert other_preserved >= 1
    text = format_group_checkbox_counts(
        inventory, frozenset(), exchange_cleanup_available=True
    )
    assert "1 Exchange" in text
    assert "1 Exchange preserved" in text
