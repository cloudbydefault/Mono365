"""Production-safety regression tests for v0.7 offboarding."""

from __future__ import annotations

import os
from datetime import datetime
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import (
    ACTION_OFFBOARD_USERS,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import _aggregate_plan_status
from mono365.actions.offboarding_config import (
    OffboardingOptions,
    offboarding_capabilities_for_options,
    offboarding_core_capabilities,
    validate_offboarding_configuration,
    validate_offboarding_execution,
)
from mono365.actions.offboarding_execution import execute_offboard_user
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    GroupMembershipInventory,
    LicenseAssignmentInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_licenses import DirectLicenseReadResult, read_direct_license_skus
from mono365.actions.offboarding_refresh import refresh_offboarding_plan_targets
from mono365.actions.operations_offboarding import (
    execute_remove_direct_licenses,
    execute_remove_group_membership,
)
from mono365.actions.plan import (
    ActionPlan,
    ActionPlanTarget,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.collection_pages import graph_path_from_next_link
from mono365.graph.errors import GraphErrorDetails, GraphNotFoundError
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.ui.action_state import ActionFlowController
from mono365.ui.offboarding_options_dialog import (
    _group_cleanup_gate,
    _license_cleanup_gate,
)

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"
SKU = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 26, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _target(**kwargs) -> ActionTarget:
    defaults = {
        "target_type": "user",
        "object_id": TARGET,
        "display_name": "User",
        "user_principal_name": "user@example.test",
        "origin": ActionTargetOrigin.MANUAL_LIVE,
    }
    defaults.update(kwargs)
    return ActionTarget(**defaults)


def _live_user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET,
        "display_name": "User",
        "user_principal_name": "user@example.test",
        "account_enabled": True,
        "user_type": "Member",
        "mail": None,
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _user_inventory(**kwargs) -> OffboardingUserInventory:
    defaults = {
        "object_id": TARGET,
        "display_name": "User",
        "user_principal_name": "user@example.test",
        "account_enabled": True,
        "user_type": "Member",
        "is_external": False,
        "groups": (),
        "licenses": (),
        "groups_membership_complete": True,
        "groups_metadata_complete": True,
        "licenses_discovery_complete": True,
        "live_refresh_complete": True,
    }
    defaults.update(kwargs)
    return OffboardingUserInventory(**defaults)


def _inventory(*users: OffboardingUserInventory) -> OffboardingInventory:
    return OffboardingInventory(users=users or (_user_inventory(),))


# --- License tri-state ---


def test_license_read_failure_is_not_empty_success() -> None:
    client = MagicMock()
    client.get.side_effect = RuntimeError("network")
    result = read_direct_license_skus(client, TARGET)
    assert not result.readable
    assert result.sku_ids == frozenset()
    assert result.complete is False


def test_license_pre_read_failure_skips_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding.read_direct_license_skus",
        return_value=DirectLicenseReadResult(frozenset(), False, "read failed"),
    ):
        result = execute_remove_direct_licenses(
            _target(),
            mutation,
            client,
            sku_ids=(SKU,),
            sku_labels=("E3",),
        )
    mutation.post.assert_not_called()
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_license_no_direct_is_no_change() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding.read_direct_license_skus",
        return_value=DirectLicenseReadResult(frozenset(), True, None),
    ):
        result = execute_remove_direct_licenses(
            _target(),
            mutation,
            client,
            sku_ids=(SKU,),
            sku_labels=("E3",),
        )
    mutation.post.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_license_verification_read_failure_is_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.post.return_value = GraphMutationResult(
        success=True, status=200, request_id="r", payload={}
    )
    client = MagicMock()
    read_results = [
        DirectLicenseReadResult(frozenset({SKU}), True, None),
        DirectLicenseReadResult(frozenset(), False, "incomplete"),
    ]
    with patch(
        "mono365.actions.operations_offboarding.read_direct_license_skus",
        side_effect=read_results,
    ):
        result = execute_remove_direct_licenses(
            _target(),
            mutation,
            client,
            sku_ids=(SKU,),
            sku_labels=("E3",),
        )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert result.verification is VerificationState.UNCERTAIN


def test_same_sku_direct_and_inherited_verification() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.post.return_value = GraphMutationResult(
        success=True, status=200, request_id="r", payload={}
    )
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding.read_direct_license_skus",
        side_effect=[
            DirectLicenseReadResult(frozenset({SKU}), True, None),
            DirectLicenseReadResult(frozenset(), True, None),
        ],
    ):
        result = execute_remove_direct_licenses(
            _target(),
            mutation,
            client,
            sku_ids=(SKU,),
            sku_labels=("E3",),
        )
    assert result.verification is VerificationState.VERIFIED_SUCCESS


# --- Group classification ---


def test_static_security_group_removable() -> None:
    item = classify_group(
        {
            "id": GROUP,
            "displayName": "VPN",
            "groupTypes": [],
            "mailEnabled": False,
            "securityEnabled": True,
        }
    )
    assert item.action is GroupMembershipAction.REMOVABLE


def test_m365_unified_removable() -> None:
    item = classify_group(
        {
            "id": GROUP,
            "displayName": "Team",
            "groupTypes": ["Unified"],
            "mailEnabled": True,
            "securityEnabled": False,
        }
    )
    assert item.action is GroupMembershipAction.REMOVABLE


def test_mail_enabled_security_protected() -> None:
    item = classify_group(
        {
            "id": GROUP,
            "displayName": "MESG",
            "groupTypes": [],
            "mailEnabled": True,
            "securityEnabled": True,
        }
    )
    assert item.action is GroupMembershipAction.PROTECTED


def test_distribution_group_protected() -> None:
    item = classify_group(
        {
            "id": GROUP,
            "displayName": "DL",
            "groupTypes": [],
            "mailEnabled": True,
            "securityEnabled": False,
        }
    )
    assert item.action is GroupMembershipAction.PROTECTED


def test_metadata_failure_protected() -> None:
    item = classify_group({"id": GROUP, "_metadata_verified": False})
    assert "metadata" in (item.protection_reason or "").lower()


# --- Group mutation ---


def test_group_pre_read_unknown_skips_delete() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding._is_member",
        return_value=None,
    ):
        result = execute_remove_group_membership(
            _target(),
            mutation,
            client,
            group_id=GROUP,
            group_display_name="G",
        )
    mutation.delete_reference.assert_not_called()
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_delete_reference_capability_enforced() -> None:
    client = GraphMutationClient(MagicMock())
    path = f"/groups/{GROUP}/members/{TARGET}/$ref"
    with pytest.raises(ValueError, match="GroupMember"):
        client.delete_reference(
            path,
            capability=GraphCapability.USERS_READ,
        )


def test_delete_reference_rejects_user_delete() -> None:
    client = GraphMutationClient(MagicMock())
    with pytest.raises(ValueError):
        client.delete_reference(
            f"/users/{TARGET}",
            capability=GraphCapability.GROUP_MEMBERS_READWRITE,
        )


# --- Pagination ---


def test_next_link_rejects_fragment() -> None:
    with pytest.raises(ValueError, match="fragment"):
        graph_path_from_next_link(
            "https://graph.microsoft.com/v1.0/users#frag"
        )


def test_next_link_rejects_non_default_port() -> None:
    with pytest.raises(ValueError, match="port"):
        graph_path_from_next_link(
            "https://graph.microsoft.com:8443/v1.0/users"
        )


# --- Config / capabilities ---


def test_guest_only_core_skips_revoke_capability() -> None:
    inv = _inventory(_user_inventory(is_external=True, user_type="Guest"))
    caps = offboarding_core_capabilities(inv)
    assert GraphCapability.USER_REVOKE_SESSIONS not in caps


def test_mixed_targets_require_revoke_capability() -> None:
    inv = _inventory(
        _user_inventory(is_external=False),
        _user_inventory(
            object_id="dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            is_external=True,
            user_type="Guest",
        ),
    )
    caps = offboarding_core_capabilities(inv)
    assert GraphCapability.USER_REVOKE_SESSIONS in caps


def test_group_cleanup_requires_groups_read() -> None:
    options = OffboardingOptions(remove_direct_groups=True)
    caps = offboarding_capabilities_for_options(options, _inventory())
    assert GraphCapability.GROUPS_READ in caps


def test_validate_rejects_incomplete_group_discovery() -> None:
    inv = _inventory(
        _user_inventory(groups_metadata_complete=False, groups_membership_complete=True)
    )
    with pytest.raises(ValueError, match="Group"):
        validate_offboarding_configuration(
            OffboardingOptions(remove_direct_groups=True),
            inv,
        )


def test_validate_licenses_incomplete_does_not_block_groups_only() -> None:
    inv = _inventory(_user_inventory(licenses_discovery_complete=False))
    validate_offboarding_configuration(OffboardingOptions(), inv)
    with pytest.raises(ValueError, match="License"):
        validate_offboarding_configuration(
            OffboardingOptions(remove_direct_licenses=True),
            inv,
        )


# --- Composite ---


def test_already_disabled_skips_patch_continues_revoke() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.post.return_value = GraphMutationResult(
        success=True, status=200, request_id="r", payload={"value": True}
    )
    users = MagicMock()
    client = MagicMock()
    live = _live_user(account_enabled=False)
    results = execute_offboard_user(
        _target(live_user=live),
        mutation,
        users,
        client,
        options=OffboardingOptions(),
        inventory=_user_inventory(),
    )
    mutation.patch.assert_not_called()
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    assert results[1].outcome is TargetOutcome.SUCCEEDED


def test_incomplete_group_inventory_blocks_deletes() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.post.return_value = GraphMutationResult(
        success=True, status=200, request_id="r", payload={"value": True}
    )
    users = MagicMock()
    users.get.return_value = _live_user()
    mutation.patch.return_value = GraphMutationResult(
        success=True, status=204, request_id="p", payload=None
    )
    client = MagicMock()
    group = GroupMembershipInventory(
        group_id=GROUP,
        display_name="G",
        action=GroupMembershipAction.REMOVABLE,
    )
    inventory = _user_inventory(
        groups=(group,),
        groups_metadata_complete=False,
    )
    with patch("mono365.actions.operations.execute_disable_user") as disable:
        disable.return_value = ActionTargetResult(
            target=_target(),
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change="Disable account",
        )
        with patch("mono365.actions.operations.execute_revoke_sessions") as revoke:
            revoke.return_value = ActionTargetResult(
                target=_target(),
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
                requested_change="Revoke sign-in sessions",
            )
            results = execute_offboard_user(
                _target(live_user=_live_user()),
                mutation,
                users,
                client,
                options=OffboardingOptions(remove_direct_groups=True),
                inventory=inventory,
            )
    mutation.delete_reference.assert_not_called()
    assert any(r.outcome is TargetOutcome.BLOCKED for r in results)


def test_aggregate_success_plus_skipped() -> None:
    target = _target()
    results = (
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change="Disable",
        ),
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SKIPPED,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="Revoke",
        ),
    )
    assert _aggregate_plan_status(results) is ActionStatus.SUCCEEDED


def test_aggregate_only_uncertain() -> None:
    target = _target()
    results = (
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            requested_change="Group",
        ),
    )
    assert _aggregate_plan_status(results) is ActionStatus.UNCERTAIN


def test_aggregate_success_and_failure_partial() -> None:
    target = _target()
    results = (
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change="Disable",
        ),
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="Group",
        ),
    )
    assert _aggregate_plan_status(results) is ActionStatus.PARTIAL


# --- Live refresh ---


def test_refresh_blocks_missing_user() -> None:
    users = MagicMock()
    users.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(status=404, code="Request_ResourceNotFound", message="gone")
    )
    plan = ActionPlan(
        operation_id="op",
        action_id=ACTION_OFFBOARD_USERS,
        action_label="Offboard",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=_target(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="",
                current_state="Enabled",
                planned_change="Offboard",
            ),
        ),
        risk_level=build_default_registry().get(ACTION_OFFBOARD_USERS).risk_level,
        status=ActionStatus.DRAFT,
        required_capabilities=capabilities_for_action(ACTION_OFFBOARD_USERS),
    )
    refreshed = refresh_offboarding_plan_targets(plan, users)
    assert refreshed.targets[0].eligibility is TargetEligibility.BLOCKED_UNRESOLVED


# --- UI gates ---


def test_separate_license_gate_when_groups_ok() -> None:
    granted = frozenset(
        {
            GraphCapability.GROUP_MEMBERS_READ,
            GraphCapability.GROUPS_READ,
            GraphCapability.GROUP_MEMBERS_READWRITE,
            GraphCapability.LICENSE_ASSIGNMENT_READWRITE,
        }
    )
    inv = _inventory(_user_inventory(licenses_discovery_complete=False))
    groups_ok, _ = _group_cleanup_gate(inv, granted)
    assert groups_ok is True
    licenses_ok, license_reason = _license_cleanup_gate(inv, granted)
    assert licenses_ok is False
    assert "License discovery" in license_reason


def test_group_metadata_permission_gate() -> None:
    granted = frozenset(
        {
            GraphCapability.GROUP_MEMBERS_READ,
            GraphCapability.GROUP_MEMBERS_READWRITE,
        }
    )
    ok, reason = _group_cleanup_gate(_inventory(), granted)
    assert ok is False
    assert "metadata" in reason.lower()


# --- Stale discovery token ---


def test_clear_plan_invalidates_discovery_token(qapp) -> None:
    from tests.test_action_flow_controller import FakeGraphService

    controller = ActionFlowController(FakeGraphService(), MagicMock())
    controller.start_action(ACTION_OFFBOARD_USERS)
    token_before = controller._offboarding_discovery_token
    controller.clear_plan()
    assert controller._offboarding_discovery_token > token_before
