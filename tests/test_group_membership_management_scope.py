"""Tests for manage group memberships scope building."""

from __future__ import annotations

import pytest

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
    capabilities_for_management_scope,
    dedupe_targets,
    validate_mutual_exclusion,
)
from mono365.graph.capabilities import GraphCapability


def test_validate_mutual_exclusion_rejects_overlap() -> None:
    with pytest.raises(ValueError, match="both Add and Remove"):
        validate_mutual_exclusion(frozenset({"abc"}), frozenset({"ABC"}))


def test_validate_mutual_exclusion_allows_disjoint() -> None:
    validate_mutual_exclusion(frozenset({"a"}), frozenset({"b"}))


def test_dedupe_targets_by_object_id() -> None:
    first = GroupMembershipManagementTarget("id-1", "One", "one@contoso.com")
    second = GroupMembershipManagementTarget("ID-1", "One again", "one@contoso.com")
    third = GroupMembershipManagementTarget("id-2", "Two", "two@contoso.com")
    assert dedupe_targets((first, second, third)) == (first, third)


def test_capabilities_for_graph_only_scope() -> None:
    scope = GroupMembershipManagementScope(
        tenant_id="tenant",
        targets=(
            GroupMembershipManagementTarget("u1", "User", "user@contoso.com"),
        ),
        add_items=(
            GroupMembershipManagementItem(
                change_kind=GroupMembershipChangeKind.ADD,
                group_id="g1",
                display_name="Static",
                status_label="Static security",
                backend=GroupMembershipBackend.GRAPH,
            ),
        ),
        remove_items=(),
    )
    caps = capabilities_for_management_scope(scope)
    assert GraphCapability.GROUP_MEMBERS_READWRITE in caps
    assert GraphCapability.GROUPS_READ in caps


def test_capabilities_for_exchange_item_still_includes_graph_readwrite() -> None:
    from mono365.actions.offboarding_inventory import ExchangeGroupKind

    scope = GroupMembershipManagementScope(
        tenant_id="tenant",
        targets=(
            GroupMembershipManagementTarget("u1", "User", "user@contoso.com"),
        ),
        add_items=(),
        remove_items=(
            GroupMembershipManagementItem(
                change_kind=GroupMembershipChangeKind.REMOVE,
                group_id="g2",
                display_name="DL",
                status_label="Distribution",
                backend=GroupMembershipBackend.EXCHANGE,
                exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
                exchange_primary_smtp="dl@contoso.com",
            ),
        ),
    )
    caps = capabilities_for_management_scope(scope)
    assert GraphCapability.GROUP_MEMBERS_READWRITE not in caps
