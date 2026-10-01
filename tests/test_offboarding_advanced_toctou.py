"""TOCTOU and scope-safety regression tests for v0.8 offboarding."""

from unittest.mock import MagicMock, patch

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    EligibleRoleAssignmentInventory,
    ManagerInventory,
)
from mono365.actions.operations_offboarding_advanced import (
    execute_remove_access_package,
    execute_remove_eligible_directory_role,
    execute_remove_manager,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.graph.offboarding_advanced_read import discover_eligible_directory_roles

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )


def _eligible(
    *,
    schedule_id: str = "s1",
    role_definition_id: str = "role-def",
    directory_scope_id: str | None = "/",
    app_scope_id: str | None = None,
) -> EligibleRoleAssignmentInventory:
    return EligibleRoleAssignmentInventory(
        schedule_id=schedule_id,
        role_definition_id=role_definition_id,
        display_name="Role",
        directory_scope_id=directory_scope_id,
        app_scope_id=app_scope_id,
    )


def test_discovery_preserves_tenant_wide_directory_scope() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (
            (
                {
                    "id": "s1",
                    "roleDefinitionId": "role-def",
                    "directoryScopeId": "/",
                },
            ),
            True,
        ),
    ):
        with patch(
            "mono365.graph.offboarding_advanced_read.resolve_role_definition_name",
            lambda *_a, **_k: "Role",
        ):
            items, complete, _error = discover_eligible_directory_roles(client, TARGET)
    assert complete is True
    assert items[0].directory_scope_id == "/"
    assert items[0].app_scope_id is None


def test_discovery_preserves_admin_unit_scope() -> None:
    client = MagicMock()
    au_scope = "/administrativeUnits/au-123"
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (
            (
                {
                    "id": "s1",
                    "roleDefinitionId": "role-def",
                    "directoryScopeId": au_scope,
                },
            ),
            True,
        ),
    ):
        with patch(
            "mono365.graph.offboarding_advanced_read.resolve_role_definition_name",
            lambda *_a, **_k: "Role",
        ):
            items, complete, _error = discover_eligible_directory_roles(client, TARGET)
    assert complete is True
    assert items[0].directory_scope_id == au_scope


def test_discovery_preserves_app_scope() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (
            (
                {
                    "id": "s1",
                    "roleDefinitionId": "role-def",
                    "appScopeId": "app-scope-1",
                },
            ),
            True,
        ),
    ):
        with patch(
            "mono365.graph.offboarding_advanced_read.resolve_role_definition_name",
            lambda *_a, **_k: "Role",
        ):
            items, complete, _error = discover_eligible_directory_roles(client, TARGET)
    assert complete is True
    assert items[0].app_scope_id == "app-scope-1"


def test_discovery_missing_scope_incomplete() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (
            ({"id": "s1", "roleDefinitionId": "role-def"},),
            True,
        ),
    ):
        items, complete, _error = discover_eligible_directory_roles(client, TARGET)
    assert items == ()
    assert complete is False


def test_pim_missing_scope_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    assignment = EligibleRoleAssignmentInventory(
        schedule_id="s1",
        role_definition_id="role-def",
        display_name="Role",
        directory_scope_id=None,
        app_scope_id=None,
    )
    result = execute_remove_eligible_directory_role(
        _target(),
        mutation,
        MagicMock(),
        assignment=assignment,
    )
    mutation.post.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED


def test_pim_stale_schedule_absent_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    with patch(
        "mono365.actions.operations_offboarding_advanced._eligible_pre_mutation_state",
        return_value="absent",
    ):
        result = execute_remove_eligible_directory_role(
            _target(),
            mutation,
            MagicMock(),
            assignment=_eligible(),
        )
    mutation.post.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_pim_changed_scope_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    with patch(
        "mono365.actions.operations_offboarding_advanced._eligible_pre_mutation_state",
        return_value="changed",
    ):
        result = execute_remove_eligible_directory_role(
            _target(),
            mutation,
            MagicMock(),
            assignment=_eligible(),
        )
    mutation.post.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED
    assert "changed after preview" in (result.safe_error or "")


def test_pim_changed_role_definition_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    with patch(
        "mono365.actions.operations_offboarding_advanced._eligible_pre_mutation_state",
        return_value="changed",
    ):
        result = execute_remove_eligible_directory_role(
            _target(),
            mutation,
            MagicMock(),
            assignment=_eligible(),
        )
    mutation.post.assert_not_called()


def test_pim_unreadable_eligibility_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    with patch(
        "mono365.actions.operations_offboarding_advanced._eligible_pre_mutation_state",
        return_value="unreadable",
    ):
        result = execute_remove_eligible_directory_role(
            _target(),
            mutation,
            MagicMock(),
            assignment=_eligible(),
        )
    mutation.post.assert_not_called()
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_manager_same_manager_allows_delete() -> None:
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
        side_effect=[(manager, True), (ManagerInventory(has_manager=False), True)],
    ):
        execute_remove_manager(
            _target(),
            mutation,
            MagicMock(),
            manager=manager,
            manager_discovery_complete=True,
        )
    mutation.delete_user_manager_reference.assert_called_once()


def test_manager_current_absent_no_delete() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    captured = ManagerInventory(has_manager=True, object_id="m1", display_name="Boss")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_manager",
        return_value=(ManagerInventory(has_manager=False), True),
    ):
        result = execute_remove_manager(
            _target(),
            mutation,
            MagicMock(),
            manager=captured,
            manager_discovery_complete=True,
        )
    mutation.delete_user_manager_reference.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_manager_current_changed_no_delete() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    captured = ManagerInventory(has_manager=True, object_id="m1", display_name="Boss")
    current = ManagerInventory(has_manager=True, object_id="m2", display_name="Other")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_manager",
        return_value=(current, True),
    ):
        result = execute_remove_manager(
            _target(),
            mutation,
            MagicMock(),
            manager=captured,
            manager_discovery_complete=True,
        )
    mutation.delete_user_manager_reference.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED
    assert "manager changed after preview" in (result.safe_error or "").casefold()


def test_manager_current_unreadable_no_delete() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    captured = ManagerInventory(has_manager=True, object_id="m1", display_name="Boss")
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_manager",
        return_value=(None, False),
    ):
        result = execute_remove_manager(
            _target(),
            mutation,
            MagicMock(),
            manager=captured,
            manager_discovery_complete=True,
        )
    mutation.delete_user_manager_reference.assert_not_called()
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_access_package_present_allows_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.admin_remove_access_package.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="r",
        payload=None,
    )
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Pkg", "delivered")
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        side_effect=[True, False],
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced.poll_until",
            return_value=True,
        ):
            execute_remove_access_package(
                _target(),
                mutation,
                MagicMock(),
                assignment=assignment,
                sleep=lambda _s: None,
                clock=lambda: 0.0,
            )
    mutation.admin_remove_access_package.assert_called_once()


def test_access_package_unreadable_no_post() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    assignment = AccessPackageAssignmentInventory("p1", "pkg1", "Pkg", "delivered")
    with patch(
        "mono365.actions.operations_offboarding_advanced._package_delivered",
        return_value=None,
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
    assert result.outcome is TargetOutcome.UNCERTAIN
