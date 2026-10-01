"""v0.8 advanced offboarding mutation and verification tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    AppAssignmentSource,
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)
from mono365.actions.operations_offboarding_advanced import (
    execute_remove_access_package,
    execute_remove_direct_directory_role,
    execute_remove_eligible_directory_role,
    execute_remove_enterprise_app,
    execute_remove_manager,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphPermissionError
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )


def _direct_app(assignment_id: str = "a1") -> EnterpriseAppAssignmentInventory:
    return EnterpriseAppAssignmentInventory(
        assignment_id=assignment_id,
        resource_id="r1",
        display_name="Salesforce",
        principal_id=TARGET,
        assignment_source=AppAssignmentSource.DIRECT,
    )


def _inherited_app(assignment_id: str = "a2") -> EnterpriseAppAssignmentInventory:
    return EnterpriseAppAssignmentInventory(
        assignment_id=assignment_id,
        resource_id="r2",
        display_name="ServiceNow",
        principal_id=GROUP,
        assignment_source=AppAssignmentSource.GROUP_INHERITED,
        assigned_by_group_id=GROUP,
    )


def _fake_clock() -> tuple[dict, callable]:
    state = {"t": 0.0}

    def clock() -> float:
        return state["t"]

    def tick(seconds: float) -> None:
        state["t"] += seconds

    return state, tick


def test_enterprise_app_inherited_blocked_without_delete() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    result = execute_remove_enterprise_app(
        _target(),
        mutation,
        MagicMock(),
        assignment=_inherited_app(),
    )
    mutation.delete_user_app_role_assignment.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED


def test_enterprise_app_direct_delete_path_and_capability() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r1",
        payload=None,
    )
    client = MagicMock()
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=[
            ((_direct_app(),), True),
            ((_direct_app(),), True),
            ((), True),
        ],
    ):
        result = execute_remove_enterprise_app(
            _target(),
            mutation,
            client,
            assignment=_direct_app(),
        )
    mutation.delete_user_app_role_assignment.assert_called_once()
    call = mutation.delete_user_app_role_assignment.call_args
    assert f"/users/{TARGET}/appRoleAssignments/a1" in call.args[0]
    assert call.kwargs["capability"] is GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_enterprise_app_network_ambiguity_absent_verified() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "timeout")
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=[
            ((_direct_app(),), True),
            ((_direct_app(),), True),
            ((), True),
        ],
    ):
        result = execute_remove_enterprise_app(
            _target(),
            mutation,
            MagicMock(),
            assignment=_direct_app(),
        )
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    mutation.delete_user_app_role_assignment.assert_called_once()


def test_enterprise_app_network_ambiguity_still_present_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "timeout")
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=lambda *_a, **_k: ((_direct_app(),), True),
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced.poll_until",
            return_value=False,
        ):
            result = execute_remove_enterprise_app(
                _target(),
                mutation,
                MagicMock(),
                assignment=_direct_app(),
                sleep=lambda _s: None,
                clock=lambda: 0.0,
            )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_access_package_admin_remove_body_and_single_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.admin_remove_access_package.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="req",
        payload=None,
        retry_after=2.0,
    )
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Finance", "delivered")
    _, tick = _fake_clock()
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        side_effect=[True, False],
    ):
        execute_remove_access_package(
            _target(),
            mutation,
            MagicMock(),
            assignment=assignment,
            sleep=tick,
            clock=lambda: 0.0,
        )
    mutation.admin_remove_access_package.assert_called_once()
    assert mutation.admin_remove_access_package.call_args.kwargs["assignment_id"] == "p1"


def test_access_package_known_success_acknowledged_delayed() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.admin_remove_access_package.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="req",
        payload=None,
    )
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Finance", "delivered")
    state, tick = _fake_clock()
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        return_value=True,
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced.poll_until",
            return_value=False,
        ):
            result = execute_remove_access_package(
                _target(),
                mutation,
                MagicMock(),
                assignment=assignment,
                sleep=tick,
                clock=lambda: state["t"],
            )
    assert result.verification is VerificationState.ACKNOWLEDGED_DELAYED


def test_access_package_network_ambiguity_still_delivered_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.admin_remove_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "ambiguous")
    )
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Finance", "delivered")
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        return_value=True,
    ):
        result = execute_remove_access_package(
            _target(),
            mutation,
            MagicMock(),
            assignment=assignment,
            sleep=lambda _s: None,
            clock=lambda: 0.0,
        )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert result.verification is not VerificationState.ACKNOWLEDGED_DELAYED
    mutation.admin_remove_access_package.assert_called_once()


def test_access_package_pre_read_absent_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Finance", "delivered")
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        return_value=False,
    ):
        result = execute_remove_access_package(
            _target(),
            mutation,
            MagicMock(),
            assignment=assignment,
            sleep=lambda _s: None,
            clock=lambda: 0.0,
        )
    mutation.admin_remove_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_access_package_403_safe_failure() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.admin_remove_access_package.side_effect = GraphPermissionError(
        GraphErrorDetails(403, "Authorization_RequestDenied", "denied", request_id="x")
    )
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Finance", "delivered")
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        return_value=True,
    ):
        result = execute_remove_access_package(
            _target(),
            mutation,
            MagicMock(),
            assignment=assignment,
            sleep=lambda _s: None,
            clock=lambda: 0.0,
        )
    assert result.outcome is TargetOutcome.FAILED
    assert "Access Package" in (result.safe_error or "")


def test_pim_admin_remove_body_retains_scopes() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=201,
        request_id="r",
        payload=None,
    )
    assignment = EligibleRoleAssignmentInventory(
        schedule_id="s1",
        role_definition_id="role-def",
        display_name="Privileged Role Admin",
        app_scope_id="app-scope",
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced._eligible_pre_mutation_state",
        return_value="ok",
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced._eligible_present",
            return_value=False,
        ):
            execute_remove_eligible_directory_role(
                _target(),
                mutation,
                MagicMock(),
                assignment=assignment,
                sleep=lambda _s: None,
                clock=lambda: 0.0,
            )
    body = mutation.post.call_args.kwargs["json_body"]
    assert body["action"] == "adminRemove"
    assert body["roleDefinitionId"] == "role-def"
    assert body["appScopeId"] == "app-scope"
    assert "directoryScopeId" not in body


def test_pim_network_ambiguity_present_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.post.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "x")
    )
    assignment = EligibleRoleAssignmentInventory(
        schedule_id="s1",
        role_definition_id="role-def",
        display_name="Role",
        directory_scope_id="/",
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced._eligible_pre_mutation_state",
        return_value="ok",
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced._eligible_present",
            return_value=True,
        ):
            result = execute_remove_eligible_directory_role(
                _target(),
                mutation,
                MagicMock(),
                assignment=assignment,
                sleep=lambda _s: None,
                clock=lambda: 0.0,
            )
    assert result.outcome is TargetOutcome.UNCERTAIN
    mutation.post.assert_called_once()


def test_direct_role_delete_endpoint_and_ambiguity() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_directory_role_assignment.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r",
        payload=None,
    )
    assignment = DirectoryRoleAssignmentInventory("ra1", "role1", "User Administrator")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_direct_directory_roles",
        side_effect=[((assignment,), True, None), ((), True, None)],
    ):
        result = execute_remove_direct_directory_role(
            _target(),
            mutation,
            MagicMock(),
            assignment=assignment,
        )
    path = mutation.delete_directory_role_assignment.call_args.args[0]
    assert path == "/roleManagement/directory/roleAssignments/ra1"
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_direct_role_network_ambiguity_present_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_directory_role_assignment.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "x")
    )
    assignment = DirectoryRoleAssignmentInventory("ra1", "role1", "User Administrator")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_direct_directory_roles",
        side_effect=[((assignment,), True, None), ((assignment,), True, None)],
    ):
        result = execute_remove_direct_directory_role(
            _target(),
            mutation,
            MagicMock(),
            assignment=assignment,
        )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_manager_delete_ref_and_verified() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_manager_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r",
        payload=None,
    )
    manager = ManagerInventory(has_manager=True, object_id="m1", display_name="Boss")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_manager",
        side_effect=[
            (manager, True),
            (ManagerInventory(has_manager=False), True),
        ],
    ):
        result = execute_remove_manager(
            _target(),
            mutation,
            MagicMock(),
            manager=manager,
            manager_discovery_complete=True,
        )
    assert f"/users/{TARGET}/manager/$ref" in mutation.delete_user_manager_reference.call_args.args[0]
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_manager_network_ambiguity_still_present_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_manager_reference.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "x")
    )
    manager = ManagerInventory(has_manager=True, object_id="m1", display_name="Boss")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_manager",
        side_effect=[(manager, True), (manager, True)],
    ):
        result = execute_remove_manager(
            _target(),
            mutation,
            MagicMock(),
            manager=manager,
            manager_discovery_complete=True,
        )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_execution_uses_direct_apps_only() -> None:
    from mono365.actions.offboarding_execution import _run_enterprise_app_cleanup
    from mono365.actions.offboarding_inventory import OffboardingUserInventory

    direct = _direct_app()
    user = OffboardingUserInventory(
        object_id=TARGET,
        display_name="U",
        user_principal_name="u@test",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=(),
        licenses=(),
        enterprise_apps=(direct, _inherited_app()),
        enterprise_apps_discovery_complete=True,
    )
    mutation = MagicMock(spec=GraphMutationClient)
    with patch(
        "mono365.actions.offboarding_execution.execute_remove_enterprise_app",
        side_effect=lambda *a, **k: MagicMock(),
    ) as remover:
        _run_enterprise_app_cleanup(_target(), mutation, MagicMock(), user)
    remover.assert_called_once()
    assert remover.call_args.kwargs["assignment"] is direct


def test_inventory_direct_inherited_counts() -> None:
    from mono365.actions.offboarding_inventory import OffboardingUserInventory

    user = OffboardingUserInventory(
        object_id=TARGET,
        display_name="U",
        user_principal_name="u@test",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=(),
        licenses=(),
        enterprise_apps=(_direct_app(), _inherited_app()),
    )
    assert user.direct_enterprise_app_count == 1
    assert user.inherited_enterprise_app_count == 1
