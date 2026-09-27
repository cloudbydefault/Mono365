import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox

from mono365.actions.definitions import (
    ACTION_OFFBOARD_USERS,
    build_default_registry,
    capabilities_for_action,
)
from mono365.actions.engine import _aggregate_plan_status
from mono365.actions.models import RiskLevel
from mono365.actions.offboarding_config import (
    OffboardingOptions,
    offboarding_capabilities_for_options,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import GroupMembershipAction
from mono365.actions.offboarding_policy import offboard_self_block_reason
from mono365.actions.operations_offboarding import execute_remove_group_membership
from mono365.actions.plan import (
    ActionPlan,
    ActionStatus,
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.collection_pages import graph_path_from_next_link
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.ui.offboarding_options_dialog import OffboardingOptionsDialog
from mono365.actions.offboarding_inventory import (
    OffboardingInventory,
    OffboardingUserInventory,
)

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 26, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_registry_offboard_users_definition() -> None:
    item = build_default_registry().get(ACTION_OFFBOARD_USERS)
    assert item.label == "Offboard users"
    assert item.risk_level is RiskLevel.DESTRUCTIVE
    assert item.supports_bulk
    assert item.preview_required
    assert item.supports_verification


def test_base_capabilities_without_optional_cleanup() -> None:
    caps = capabilities_for_action(ACTION_OFFBOARD_USERS)
    assert GraphCapability.USER_ENABLE_DISABLE_ACCOUNT in caps
    assert GraphCapability.GROUP_MEMBERS_READWRITE not in caps


def test_dynamic_capabilities_when_cleanup_selected() -> None:
    options = OffboardingOptions(remove_direct_groups=True, remove_direct_licenses=True)
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="User",
                user_principal_name="user@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(),
            ),
        )
    )
    caps = offboarding_capabilities_for_options(options, inventory)
    assert GraphCapability.GROUP_MEMBERS_READ in caps
    assert GraphCapability.GROUPS_READ in caps
    assert GraphCapability.LICENSE_ASSIGNMENT_READWRITE in caps


def test_self_offboarding_blocked() -> None:
    assert offboard_self_block_reason(
        operator_object_id=OPERATOR,
        target_object_id=OPERATOR,
    )


def test_aggregate_skipped_is_neutral() -> None:
    target = ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )
    results = (
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change="Disable account",
        ),
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SKIPPED,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="Revoke sign-in sessions",
        ),
    )
    assert _aggregate_plan_status(results) is ActionStatus.SUCCEEDED


def test_classify_dynamic_group_protected() -> None:
    item = classify_group(
        {
            "id": "g1",
            "displayName": "All Employees",
            "membershipRule": "user.department -eq 'Sales'",
        }
    )
    assert item.action is GroupMembershipAction.PROTECTED
    assert item.protection_reason == "Dynamic membership"


def test_classify_role_assignable_protected() -> None:
    item = classify_group(
        {"id": "g1", "displayName": "Tier0", "isAssignableToRole": True}
    )
    assert item.action is GroupMembershipAction.PROTECTED
    assert item.is_role_assignable is True


def test_next_link_validation_rejects_untrusted_host() -> None:
    with pytest.raises(ValueError, match="host"):
        graph_path_from_next_link("https://evil.example/v1.0/users?$top=1")


def test_next_link_validation_accepts_graph_host() -> None:
    path = graph_path_from_next_link(
        "https://graph.microsoft.com/v1.0/users?$skiptoken=abc"
    )
    assert path.startswith("/users?")


def test_group_removal_uses_ref_endpoint() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="rid",
        payload=None,
    )
    client = MagicMock()
    client.get = MagicMock()
    from mono365.graph.collection_pages import fetch_collection_pages

    from unittest.mock import patch

    with patch(
        "mono365.actions.operations_offboarding.fetch_collection_pages",
        return_value=([], True),
    ):
        target = ActionTarget(
            target_type="user",
            object_id=TARGET,
            display_name="User",
            user_principal_name="user@example.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
        )
        with patch(
            "mono365.actions.operations_offboarding._is_member",
            return_value=True,
        ):
            execute_remove_group_membership(
                target,
                mutation,
                client,
                group_id="gggggggg-gggg-4ggg-8ggg-gggggggggggg",
                group_display_name="VPN",
            )
    path = mutation.delete_reference.call_args.args[0]
    assert path.endswith("/$ref")
    assert "/members/" in path


def test_offboarding_dialog_defaults(qapp) -> None:
    from mono365.actions.plan import ActionPlanTarget, TargetEligibility
    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.models import GraphSession

    plan_target = ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id=TARGET,
            display_name="Adele",
            user_principal_name="adele@example.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
        ),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="",
        current_state="Enabled",
        planned_change="Offboard user",
    )
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="Adele",
                user_principal_name="adele@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(),
            ),
        )
    )
    session = GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset(
            {
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
                GraphCapability.LICENSE_ASSIGNMENT_READWRITE,
            }
        ),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    dialog = OffboardingOptionsDialog((plan_target,), inventory, session)
    assert dialog.windowTitle() == "Offboard users"
    assert dialog.minimumWidth() >= 880
    assert not dialog._groups.isChecked()
    assert not dialog._licenses.isChecked()
    box = dialog.findChild(QDialogButtonBox)
    assert box.button(QDialogButtonBox.StandardButton.Ok).text() == "Continue to preview"
