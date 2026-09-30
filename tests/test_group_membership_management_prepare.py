"""Scope preparation for manage group memberships."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mono365.actions.group_membership_management import GroupMembershipBackend
from mono365.actions.group_membership_management_prepare import (
    build_group_membership_management_scope,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.graph.group_membership_read import DirectGroupMembershipIdsResult
from tests.group_membership_management_helpers import GROUP_A, TENANT, USER1, USER2
from tests.group_membership_management_helpers import (
    GROUP_A,
    GROUP_B,
    GROUP_C,
    TENANT,
    USER1,
)


def _target():
    from mono365.actions.group_membership_management import GroupMembershipManagementTarget

    return GroupMembershipManagementTarget(USER1, "User", "user@contoso.com")


def test_selection_order_preserved_in_frozen_scope(monkeypatch) -> None:
    users = MagicMock()
    users.get.return_value = MagicMock(
        id=USER1,
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
    )
    client = MagicMock()

    def meta(_client, gid):
        return classify_group(
            {
                "id": gid,
                "displayName": gid,
                "groupTypes": [],
                "securityEnabled": True,
                "mailEnabled": False,
                "onPremisesSyncEnabled": False,
            }
        )

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_classified_group_metadata",
        meta,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_direct_group_membership_ids",
        lambda _c, _u: DirectGroupMembershipIdsResult((), complete=True),
    )
    scope = build_group_membership_management_scope(
        tenant_id=TENANT,
        users=users,
        client=client,
        targets=(_target(),),
        add_group_ids=(GROUP_B, GROUP_A, GROUP_C),
        remove_group_ids=(),
        exchange=None,
    )
    assert [item.group_id for item in scope.add_items] == [GROUP_B, GROUP_A, GROUP_C]


def test_prepare_blocks_when_exchange_disconnected_for_exchange_group(monkeypatch) -> None:
    dg = classify_group(
        {
            "id": GROUP_A,
            "displayName": "DL",
            "groupTypes": [],
            "securityEnabled": False,
            "mailEnabled": True,
            "onPremisesSyncEnabled": False,
        }
    )
    users = MagicMock()
    users.get.return_value = MagicMock(
        id=USER1,
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_classified_group_metadata",
        lambda _c, _g: dg,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_direct_group_membership_ids",
        lambda _c, _u: DirectGroupMembershipIdsResult((), complete=True),
    )
    with pytest.raises(ValueError, match="Exchange"):
        build_group_membership_management_scope(
            tenant_id=TENANT,
            users=users,
            client=MagicMock(),
            targets=(_target(),),
            add_group_ids=(GROUP_A,),
            remove_group_ids=(),
            exchange=None,
        )


def test_prepare_enriches_exchange_canonical_identity(monkeypatch) -> None:
    dg = classify_group(
        {
            "id": GROUP_A,
            "displayName": "DL",
            "groupTypes": [],
            "securityEnabled": False,
            "mailEnabled": True,
            "onPremisesSyncEnabled": False,
            "mail": "dl@contoso.com",
        }
    )
    users = MagicMock()
    users.get.return_value = MagicMock(
        id=USER1,
        display_name="User",
        user_principal_name="user@contoso.com",
        mail=None,
    )
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_classified_group_metadata",
        lambda _c, _g: dg,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_direct_group_membership_ids",
        lambda _c, _u: DirectGroupMembershipIdsResult((), complete=True),
    )
    from mono365.exchange.models import ExchangeGroupSnapshot

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_exchange_preview.fetch_distribution_group",
        lambda _w, _i: ExchangeGroupSnapshot(
            identity="dl@contoso.com",
            display_name="DL",
            primary_smtp_address="dl@contoso.com",
            recipient_type_details="MailUniversalDistributionGroup",
            is_dynamic=False,
            external_directory_object_id=GROUP_A,
            is_dir_synced=False,
        ),
    )
    scope = build_group_membership_management_scope(
        tenant_id=TENANT,
        users=users,
        client=MagicMock(),
        targets=(_target(),),
        add_group_ids=(GROUP_A,),
        remove_group_ids=(),
        exchange=exchange,
    )
    assert scope.add_items[0].backend is GroupMembershipBackend.EXCHANGE
    assert scope.add_items[0].exchange_canonical_identity == "dl@contoso.com"


def test_membership_discovery_once_per_target_during_prepare(monkeypatch) -> None:
    from mono365.actions.group_membership_management import GroupMembershipManagementTarget

    users = MagicMock()

    def get_user(oid: str):
        return MagicMock(
            id=oid,
            display_name=oid,
            user_principal_name=f"{oid[:4]}@contoso.com",
            mail=None,
        )

    users.get.side_effect = get_user
    counts: dict[str, int] = {}

    def read_ids(_client, user_id: str):
        counts[user_id] = counts.get(user_id, 0) + 1
        return DirectGroupMembershipIdsResult((), complete=True)

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_classified_group_metadata",
        lambda _c, gid: classify_group(
            {
                "id": gid,
                "displayName": gid,
                "groupTypes": [],
                "securityEnabled": True,
                "mailEnabled": False,
                "onPremisesSyncEnabled": False,
            }
        ),
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_prepare.read_direct_group_membership_ids",
        read_ids,
    )
    u1 = GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com")
    u2 = GroupMembershipManagementTarget(USER2, "U2", "u2@contoso.com")
    build_group_membership_management_scope(
        tenant_id=TENANT,
        users=users,
        client=MagicMock(),
        targets=(u1, u2),
        add_group_ids=(GROUP_A,),
        remove_group_ids=(),
        exchange=None,
    )
    assert counts == {USER1: 1, USER2: 1}
