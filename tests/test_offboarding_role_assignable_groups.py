"""Role-assignable direct group cleanup scope, mutation, and execution."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.offboarding_config import (
    OffboardingOptions,
    offboarding_capabilities_for_options,
)
from mono365.actions.offboarding_execution import _run_standard_graph_cleanup
from mono365.actions.offboarding_group_scope import (
    GroupRemovalKind,
    attach_group_execution_scope,
    build_group_execution_scope,
    format_group_checkbox_counts,
    group_cleanup_actionable,
    group_tab_action_label,
    role_assignable_cleanup_available,
    targeted_group_totals,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    GroupMembershipInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_preview import (
    format_offboarding_confirmation_summary,
    format_offboarding_preview_summary,
)
from mono365.actions.operations_offboarding_role_assignable import (
    execute_remove_role_assignable_group_membership,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphPermissionError, GraphErrorDetails
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

GROUP = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _group(
    *,
    group_id: str = GROUP,
    action: GroupMembershipAction = GroupMembershipAction.REMOVABLE,
    is_role_assignable: bool = False,
    status_label: str = "Static cloud security",
) -> GroupMembershipInventory:
    return GroupMembershipInventory(
        group_id=group_id,
        display_name="G",
        action=action,
        status_label=status_label,
        is_role_assignable=is_role_assignable,
    )


def _user(*groups: GroupMembershipInventory) -> OffboardingUserInventory:
    return OffboardingUserInventory(
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.com",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=tuple(groups),
        licenses=(),
    )


def _inventory(*users: OffboardingUserInventory) -> OffboardingInventory:
    return OffboardingInventory(users=tuple(users))


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.com",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )


def _all_group_caps() -> frozenset[GraphCapability]:
    return frozenset(
        {
            GraphCapability.GROUP_MEMBERS_READ,
            GraphCapability.GROUPS_READ,
            GraphCapability.GROUP_MEMBERS_READWRITE,
            GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
        }
    )


def test_classify_role_assignable_protected_and_typed() -> None:
    item = classify_group(
        {"id": "g1", "displayName": "Tier0", "isAssignableToRole": True}
    )
    assert item.action is GroupMembershipAction.PROTECTED
    assert item.is_role_assignable is True


def test_classify_static_removable_not_role_assignable() -> None:
    item = classify_group(
        {
            "id": "g1",
            "displayName": "Sec",
            "groupTypes": [],
            "securityEnabled": True,
            "mailEnabled": False,
        }
    )
    assert item.action is GroupMembershipAction.REMOVABLE
    assert item.is_role_assignable is False


@pytest.mark.parametrize(
    "payload,protected",
    [
        (
            {
                "id": "g1",
                "displayName": "Dyn",
                "groupTypes": ["Unified"],
                "mailEnabled": True,
                "securityEnabled": False,
            },
            False,
        ),
        (
            {"id": "g1", "displayName": "Dyn", "membershipRule": "x"},
            True,
        ),
        (
            {
                "id": "g1",
                "displayName": "OnPrem",
                "onPremisesSyncEnabled": True,
                "groupTypes": [],
                "securityEnabled": True,
            },
            True,
        ),
        (
            {
                "id": "g1",
                "displayName": "DL",
                "groupTypes": [],
                "mailEnabled": True,
                "securityEnabled": False,
            },
            True,
        ),
        (
            {
                "id": "g1",
                "displayName": "MESG",
                "groupTypes": [],
                "mailEnabled": True,
                "securityEnabled": True,
            },
            True,
        ),
        ({"id": "g1", "_metadata_verified": False}, True),
    ],
)
def test_classify_other_groups_not_role_assignable(payload: dict, protected: bool) -> None:
    item = classify_group(payload)
    if protected:
        assert item.action is GroupMembershipAction.PROTECTED
    assert item.is_role_assignable is False


def test_scope_three_standard_one_role_assignable_privileged() -> None:
    inv = _inventory(
        _user(
            _group(group_id="s1"),
            _group(group_id="s2"),
            _group(group_id="s3"),
            _group(
                group_id="r1",
                action=GroupMembershipAction.PROTECTED,
                is_role_assignable=True,
                status_label="Role-assignable",
            ),
            _group(
                group_id="p1",
                action=GroupMembershipAction.PROTECTED,
                status_label="Dynamic",
            ),
        )
    )
    options = OffboardingOptions(remove_direct_groups=True)
    scope = build_group_execution_scope(options, inv, _all_group_caps())
    assert len([r for r in scope.removals if not r.privileged]) == 3
    assert len([r for r in scope.removals if r.privileged]) == 1
    caps = offboarding_capabilities_for_options(options, inv, _all_group_caps())
    assert GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE in caps


def test_scope_role_assignable_preserved_without_privilege() -> None:
    inv = _inventory(
        _user(
            _group(group_id="s1"),
            _group(
                group_id="r1",
                action=GroupMembershipAction.PROTECTED,
                is_role_assignable=True,
                status_label="Role-assignable",
            ),
        )
    )
    granted = frozenset(
        {
            GraphCapability.GROUP_MEMBERS_READWRITE,
            GraphCapability.GROUP_MEMBERS_READ,
            GraphCapability.GROUPS_READ,
        }
    )
    options = OffboardingOptions(remove_direct_groups=True)
    scope = build_group_execution_scope(options, inv, granted)
    assert len(scope.removals) == 1
    assert scope.removals[0].group_id == "s1"
    caps = offboarding_capabilities_for_options(options, inv, granted)
    assert GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE not in caps


def test_frozen_scope_at_attach() -> None:
    inv = _inventory(
        _user(
            _group(group_id="r1", action=GroupMembershipAction.PROTECTED, is_role_assignable=True)
        )
    )
    options = OffboardingOptions(remove_direct_groups=True)
    frozen = attach_group_execution_scope(inv, options, _all_group_caps())
    assert frozen.group_execution_scope is not None
    assert len(frozen.group_execution_scope.removals) == 1


def test_delete_role_assignable_member_ref_token_scopes() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"

    class DelHttp:
        def delete(self, url, **kwargs):
            return MagicMock(
                status_code=204,
                content=b"",
                headers={},
                json=lambda: {},
            )

    client = GraphMutationClient(auth, http=DelHttp())
    path = f"/groups/{GROUP}/members/{TARGET}/$ref"
    client.delete_role_assignable_group_member_reference(path)
    auth.acquire_access_token.assert_called_once_with(
        frozenset(
            {
                GraphCapability.GROUP_MEMBERS_READWRITE,
                GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
            }
        )
    )


def test_delete_role_assignable_rejects_group_delete() -> None:
    client = GraphMutationClient(MagicMock())
    with pytest.raises(ValueError):
        client.delete_role_assignable_group_member_reference(f"/groups/{GROUP}")


def test_role_assignable_toctou_no_delete_when_absent() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding_role_assignable._is_member",
        return_value=False,
    ):
        result = execute_remove_role_assignable_group_membership(
            _target(),
            mutation,
            client,
            group_id=GROUP,
            group_display_name="R",
        )
    mutation.delete_role_assignable_group_member_reference.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_role_assignable_toctou_blocked_when_not_role_assignable() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding_role_assignable._is_member",
        return_value=True,
    ), patch(
        "mono365.actions.operations_offboarding_role_assignable.read_group_is_role_assignable",
        return_value=False,
    ):
        result = execute_remove_role_assignable_group_membership(
            _target(),
            mutation,
            client,
            group_id=GROUP,
            group_display_name="R",
        )
    mutation.delete_role_assignable_group_member_reference.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED


def test_role_assignable_one_delete_on_success() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_role_assignable_group_member_reference.return_value = (
        GraphMutationResult(success=True, status=204, request_id="r", payload=None)
    )
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding_role_assignable._is_member",
        side_effect=[True, False],
    ), patch(
        "mono365.actions.operations_offboarding_role_assignable.read_group_is_role_assignable",
        return_value=True,
    ):
        result = execute_remove_role_assignable_group_membership(
            _target(),
            mutation,
            client,
            group_id=GROUP,
            group_display_name="R",
        )
    mutation.delete_role_assignable_group_member_reference.assert_called_once()
    assert result.outcome is TargetOutcome.SUCCEEDED


def test_role_assignable_403_safe_message() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_role_assignable_group_member_reference.side_effect = GraphPermissionError(
        GraphErrorDetails(status=403, code="Forbidden", message="nope")
    )
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding_role_assignable._is_member",
        return_value=True,
    ), patch(
        "mono365.actions.operations_offboarding_role_assignable.read_group_is_role_assignable",
        return_value=True,
    ):
        result = execute_remove_role_assignable_group_membership(
            _target(),
            mutation,
            client,
            group_id=GROUP,
            group_display_name="R",
        )
    assert result.outcome is TargetOutcome.FAILED
    assert "Role-assignable" in (result.safe_error or "")


def test_execution_uses_frozen_scope_only() -> None:
    inv_user = _user(_group(group_id="s1"))
    scope = build_group_execution_scope(
        OffboardingOptions(remove_direct_groups=True),
        _inventory(inv_user),
        _all_group_caps(),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_reference.return_value = GraphMutationResult(
        success=True, status=204, request_id=None, payload=None
    )
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding._is_member",
        side_effect=[True, False],
    ):
        results = _run_standard_graph_cleanup(
            _target(), mutation, client, inv_user, scope
        )
    assert len(results) == 1
    mutation.delete_role_assignable_group_member_reference.assert_not_called()


def test_preview_selected_privileged_lists_role_removal() -> None:
    inv = _inventory(
        _user(
            _group(group_id="s1"),
            _group(
                group_id="r1",
                action=GroupMembershipAction.PROTECTED,
                is_role_assignable=True,
                status_label="Role-assignable",
            ),
        )
    )
    inv = attach_group_execution_scope(
        inv, OffboardingOptions(remove_direct_groups=True), _all_group_caps()
    )
    text = format_offboarding_preview_summary(
        OffboardingOptions(remove_direct_groups=True),
        inv,
        granted=_all_group_caps(),
    )
    assert "standard group membership" in text
    assert "role-assignable" in text
    assert "(privileged)" in text


def test_confirmation_warning_when_role_targeted() -> None:
    inv = attach_group_execution_scope(
        _inventory(
            _user(
                _group(
                    group_id="r1",
                    action=GroupMembershipAction.PROTECTED,
                    is_role_assignable=True,
                )
            )
        ),
        OffboardingOptions(remove_direct_groups=True),
        _all_group_caps(),
    )
    text = format_offboarding_confirmation_summary(
        OffboardingOptions(remove_direct_groups=True),
        inv,
        granted=_all_group_caps(),
    )
    assert "role-assignable group membership" in text
    assert "inherited through those groups" in text


def test_group_tab_labels() -> None:
    removable = _group()
    role = _group(
        action=GroupMembershipAction.PROTECTED,
        is_role_assignable=True,
        status_label="Role-assignable",
    )
    granted = _all_group_caps()
    assert (
        group_tab_action_label(removable, granted, exchange_connected=False)
        == "Remove if selected"
    )
    assert "privileged" in group_tab_action_label(
        role, granted, exchange_connected=False
    )
    assert "unavailable" in group_tab_action_label(
        role,
        frozenset({GraphCapability.GROUP_MEMBERS_READWRITE}),
        exchange_connected=False,
    )


def test_group_cleanup_actionable_only_role_without_privilege() -> None:
    inv = _inventory(
        _user(
            _group(
                action=GroupMembershipAction.PROTECTED,
                is_role_assignable=True,
            )
        )
    )
    assert not group_cleanup_actionable(
        inv, frozenset({GraphCapability.GROUP_MEMBERS_READWRITE})
    )


def test_checkbox_counts_unavailable_suffix() -> None:
    inv = _inventory(
        _user(
            _group(group_id="s1"),
            _group(
                group_id="r1",
                action=GroupMembershipAction.PROTECTED,
                is_role_assignable=True,
            ),
        )
    )
    text = format_group_checkbox_counts(
        inv,
        frozenset({GraphCapability.GROUP_MEMBERS_READWRITE}),
    )
    assert "role-assignable unavailable" in text


def test_targeted_totals_not_selected() -> None:
    inv = _inventory(
        _user(
            _group(group_id="s1"),
            _group(
                group_id="r1",
                action=GroupMembershipAction.PROTECTED,
                is_role_assignable=True,
            ),
        )
    )
    std, exchange_rm, role_rm, role_preserved, other = targeted_group_totals(
        OffboardingOptions(remove_direct_groups=False), inv, _all_group_caps()
    )
    assert std == 0 and exchange_rm == 0 and role_rm == 0 and role_preserved == 1
