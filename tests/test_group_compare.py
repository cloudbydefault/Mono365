"""Group membership comparison domain and controller tests."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import GroupMembershipAction
from mono365.graph.models import LiveUser
from mono365.tools.group_compare import (
    GroupCopyEligibility,
    GroupPresence,
    compare_group_memberships,
    copy_eligibility_for_add,
    membership_set_from_live,
)
from mono365.ui.group_compare_state import GroupCompareController


def _live(user_id: str, name: str) -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _set(
    live: LiveUser,
    groups: tuple,
    *,
    membership_complete: bool = True,
    metadata_complete: bool = True,
) -> UserGroupMembershipSet:
    return membership_set_from_live(
        live,
        groups,
        membership_complete=membership_complete,
        metadata_complete=metadata_complete,
    )


def _static_security(group_id: str, name: str):
    return classify_group(
        {
            "id": group_id,
            "displayName": name,
            "groupTypes": [],
            "securityEnabled": True,
            "mailEnabled": False,
            "onPremisesSyncEnabled": False,
        }
    )


def _m365(group_id: str, name: str):
    return classify_group(
        {
            "id": group_id,
            "displayName": name,
            "groupTypes": ["Unified"],
            "securityEnabled": False,
            "mailEnabled": True,
            "onPremisesSyncEnabled": False,
        }
    )


def test_common_membership_one_row() -> None:
    group = _static_security("11111111-1111-4111-8111-111111111101", "Team")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (group,)), _set(u2, (group,)))
    assert len(result.rows) == 1
    assert result.common_count == 1
    assert result.rows[0].is_common


def test_same_display_name_different_ids_two_rows() -> None:
    g1 = _static_security("11111111-1111-4111-8111-111111111101", "Sales")
    g2 = _static_security("22222222-2222-4222-8222-222222222222", "Sales")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (g1,)), _set(u2, (g2,)))
    assert len(result.rows) == 2
    assert result.common_count == 0


def test_only_user1() -> None:
    group = _static_security("11111111-1111-4111-8111-111111111101", "Only1")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (group,)), _set(u2, ()))
    assert result.only_user1_count == 1
    assert result.rows[0].in_user2 is GroupPresence.MISSING


def test_only_user2() -> None:
    group = _static_security("11111111-1111-4111-8111-111111111101", "Only2")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, ()), _set(u2, (group,)))
    assert result.only_user2_count == 1
    assert result.rows[0].in_user1 is GroupPresence.MISSING


def test_static_security_graph_copyable() -> None:
    group = _static_security("11111111-1111-4111-8111-111111111101", "Sec")
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.GRAPH_COPYABLE


def test_m365_graph_copyable() -> None:
    group = _m365("11111111-1111-4111-8111-111111111101", "M365")
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.GRAPH_COPYABLE


def test_dynamic_protected() -> None:
    group = classify_group(
        {"id": "g1", "displayName": "Dyn", "membershipRule": "x"}
    )
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.PROTECTED


def test_on_prem_protected() -> None:
    group = classify_group(
        {
            "id": "g1",
            "displayName": "OnPrem",
            "onPremisesSyncEnabled": True,
            "securityEnabled": True,
            "mailEnabled": False,
        }
    )
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.PROTECTED


def test_distribution_exchange_managed() -> None:
    group = classify_group(
        {
            "id": "g1",
            "displayName": "DL",
            "mailEnabled": True,
            "securityEnabled": False,
            "groupTypes": [],
        }
    )
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.EXCHANGE_MANAGED


def test_mail_enabled_security_exchange_managed() -> None:
    group = classify_group(
        {
            "id": "g1",
            "displayName": "MESG",
            "mailEnabled": True,
            "securityEnabled": True,
            "groupTypes": [],
        }
    )
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.EXCHANGE_MANAGED


def test_role_assignable_privileged() -> None:
    group = classify_group(
        {"id": "g1", "displayName": "Role", "isAssignableToRole": True}
    )
    assert copy_eligibility_for_add(group) is GroupCopyEligibility.PRIVILEGED


def test_metadata_failure_incomplete() -> None:
    group = classify_group({"_metadata_verified": False, "displayName": "—"})
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(
        _set(u1, (group,), metadata_complete=False),
        _set(u2, ()),
    )
    assert not result.complete
    assert result.incomplete_message


def test_membership_pagination_incomplete() -> None:
    group = _static_security("11111111-1111-4111-8111-111111111101", "Team")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(
        _set(u1, (group,), membership_complete=False),
        _set(u2, ()),
    )
    assert not result.complete


def test_same_user_blocked() -> None:
    live = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    with pytest.raises(ValueError, match="different users"):
        compare_group_memberships(_set(live, ()), _set(live, ()))


class _HoldPool:
    def __init__(self) -> None:
        self.workers: list = []

    def start(self, worker) -> None:
        self.workers.append(worker)


def test_stale_graph_generation_compare_ignored(qapp) -> None:
    from unittest.mock import patch

    from mono365.graph.group_membership_read import DirectGroupMembershipReadResult
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    pool = _HoldPool()
    controller = GroupCompareController(service, thread_pool=pool)
    completed: list = []
    controller.compare_completed.connect(completed.append)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    controller.start_compare(u1, u2)
    worker = pool.workers[0]
    service.generation = 2
    with patch(
        "mono365.ui.group_compare_state.read_direct_group_memberships",
        return_value=DirectGroupMembershipReadResult((), True, True),
    ):
        worker.run()
    qapp.processEvents()
    assert not completed


def test_out_of_order_compare_ignored(qapp) -> None:
    from unittest.mock import patch

    from mono365.graph.group_membership_read import DirectGroupMembershipReadResult
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    pool = _HoldPool()
    controller = GroupCompareController(service, thread_pool=pool)
    completed: list = []
    controller.compare_completed.connect(completed.append)
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    with patch(
        "mono365.ui.group_compare_state.read_direct_group_memberships",
        return_value=DirectGroupMembershipReadResult((), True, True),
    ):
        controller.start_compare(u1, u2)
        worker_a = pool.workers[0]
        controller.start_compare(u1, u2)
        worker_b = pool.workers[1]
        worker_b.run()
        qapp.processEvents()
        assert len(completed) == 1
        worker_a.run()
        qapp.processEvents()
    assert len(completed) == 1


def test_per_slot_resolve_tokens_both_complete(qapp) -> None:
    from unittest.mock import patch

    from mono365.actions.targets import ActionTarget, ActionTargetOrigin
    from mono365.ui.group_compare_state import UserResolvePayload
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    pool = _HoldPool()
    controller = GroupCompareController(service, thread_pool=pool)
    completed: list[UserResolvePayload] = []
    controller.user_resolve_completed.connect(completed.append)
    live1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    live2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")

    def resolve_side_effect(identifiers, users):
        token = identifiers[0]
        if "one" in token.casefold():
            target = ActionTarget(
                target_type="user",
                object_id=live1.id,
                display_name=live1.display_name,
                user_principal_name=live1.user_principal_name,
                origin=ActionTargetOrigin.MANUAL_LIVE,
                live_user=live1,
                input_token=token,
            )
        else:
            target = ActionTarget(
                target_type="user",
                object_id=live2.id,
                display_name=live2.display_name,
                user_principal_name=live2.user_principal_name,
                origin=ActionTargetOrigin.MANUAL_LIVE,
                live_user=live2,
                input_token=token,
            )
        return (target,)

    with patch(
        "mono365.ui.group_compare_state.resolve_manual_users",
        side_effect=resolve_side_effect,
    ):
        controller.resolve_user(1, "user one")
        worker1 = pool.workers[0]
        controller.resolve_user(2, "user two")
        worker2 = pool.workers[1]
        worker2.run()
        qapp.processEvents()
        worker1.run()
        qapp.processEvents()
    assert len(completed) == 2
    slots = {item.slot for item in completed}
    assert slots == {1, 2}


def test_stale_same_slot_resolve_ignored(qapp) -> None:
    from unittest.mock import patch

    from mono365.actions.targets import ActionTarget, ActionTargetOrigin
    from tests.test_action_flow_controller import FakeGraphService

    service = FakeGraphService()
    pool = _HoldPool()
    controller = GroupCompareController(service, thread_pool=pool)
    completed: list = []
    controller.user_resolve_completed.connect(completed.append)
    live = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")

    def resolve_ok(_identifiers, _users):
        return (
            ActionTarget(
                target_type="user",
                object_id=live.id,
                display_name=live.display_name,
                user_principal_name=live.user_principal_name,
                origin=ActionTargetOrigin.MANUAL_LIVE,
                live_user=live,
                input_token="a",
            ),
        )

    with patch(
        "mono365.ui.group_compare_state.resolve_manual_users",
        side_effect=resolve_ok,
    ):
        controller.resolve_user(1, "a")
        worker_old = pool.workers[0]
        controller.resolve_user(1, "b")
        worker_new = pool.workers[1]
        worker_new.run()
        qapp.processEvents()
        assert len(completed) == 1
        worker_old.run()
        qapp.processEvents()
    assert len(completed) == 1


def test_fetch_user_rejects_stale_search_tenant() -> None:
    from tests.test_action_flow_controller import FakeGraphService, TENANT

    service = FakeGraphService()
    controller = GroupCompareController(service)
    with pytest.raises(ValueError, match="session changed"):
        controller.fetch_user_by_id(
            1,
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            input_token="adel",
            search_generation=service.generation,
            search_tenant_id="00000000-0000-0000-0000-000000000099",
        )


def test_common_dynamic_in_protected_filter() -> None:
    from mono365.ui.views.compare_user_groups import _row_is_protected

    dynamic = classify_group(
        {"id": "g-dyn", "displayName": "Dyn", "membershipRule": "x"}
    )
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (dynamic,)), _set(u2, (dynamic,)))
    assert result.common_count == 1
    row = result.rows[0]
    assert row.copy_eligibility is GroupCopyEligibility.PROTECTED
    assert _row_is_protected(row)


def test_common_exchange_in_protected_filter() -> None:
    from mono365.ui.views.compare_user_groups import _row_is_protected

    exchange = classify_group(
        {
            "id": "g-dl",
            "displayName": "DL",
            "mailEnabled": True,
            "securityEnabled": False,
            "groupTypes": [],
        }
    )
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (exchange,)), _set(u2, (exchange,)))
    row = result.rows[0]
    assert row.copy_eligibility is GroupCopyEligibility.EXCHANGE_MANAGED
    assert not _row_is_protected(row)


def test_common_privileged_in_protected_filter() -> None:
    from mono365.ui.views.compare_user_groups import _row_is_protected

    role = classify_group(
        {"id": "g-role", "displayName": "Role", "isAssignableToRole": True}
    )
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (role,)), _set(u2, (role,)))
    row = result.rows[0]
    assert row.copy_eligibility is GroupCopyEligibility.PRIVILEGED
    assert _row_is_protected(row)


def test_common_static_not_protected_filter() -> None:
    from mono365.ui.views.compare_user_groups import _row_is_protected

    static = _static_security("11111111-1111-4111-8111-111111111101", "Sec")
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    result = compare_group_memberships(_set(u1, (static,)), _set(u2, (static,)))
    row = result.rows[0]
    assert row.copy_eligibility is GroupCopyEligibility.GRAPH_COPYABLE
    assert not _row_is_protected(row)


def test_compare_path_does_not_call_mutations(qapp) -> None:
    from tests.test_action_flow_controller import FakeGraphService, RunPool

    from mono365.graph.group_membership_read import read_direct_group_memberships

    service = FakeGraphService()
    client = MagicMock()
    client.get.return_value = {"value": []}
    client.post = MagicMock(side_effect=AssertionError("no mutations"))
    service.graph_client = lambda: client  # type: ignore[method-assign]
    read_direct_group_memberships(client, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    client.post.assert_not_called()
    controller = GroupCompareController(service, thread_pool=RunPool())
    u1 = _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "User One")
    u2 = _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "User Two")
    controller.start_compare(u1, u2)
    qapp.processEvents()
