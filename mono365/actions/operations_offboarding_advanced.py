"""Advanced v0.8 offboarding mutations with verification."""

from __future__ import annotations

from collections.abc import Callable
import time
from urllib.parse import quote

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)
from mono365.actions.offboarding_poll import clamp_retry_after_seconds, poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.offboarding_advanced_read import (
    discover_access_packages,
    discover_direct_directory_roles,
    discover_eligible_directory_roles,
    discover_enterprise_apps,
    discover_manager,
)

_UNCERTAIN = (
    "Microsoft Graph did not return a definitive result. Verify the target "
    "before retrying."
)
_MANAGER_PERMISSION = (
    "User manager relationship could not be removed. The delegated permission "
    "or signed-in administrator role may not permit this change."
)
_APP_PERMISSION = (
    "Enterprise application assignment could not be removed. The delegated "
    "permission or signed-in administrator role may not permit this change."
)
_PACKAGE_PERMISSION = (
    "Access Package assignment could not be removed. The delegated permission "
    "or signed-in administrator role may not permit this change."
)
_ROLE_PERMISSION = (
    "Directory role assignment could not be removed. The delegated permission "
    "or signed-in administrator role may not permit this privileged operation."
)
_PIM_PERMISSION = (
    "Eligible role assignment could not be removed. The delegated permission "
    "or signed-in administrator role may not permit this PIM operation."
)
_MANAGER_UNVERIFIED = "Current manager relationship could not be verified."
_APP_VERIFY_TIMEOUT_S = 25.0
_APP_VERIFY_INTERVAL_S = 2.0
_MANAGER_CHANGED_AFTER_PREVIEW = (
    "The user's manager changed after preview. No manager change was made."
)
_PIM_CHANGED_AFTER_PREVIEW = (
    "The eligible role assignment changed after preview. No PIM change was made."
)


def execute_remove_manager(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    manager: ManagerInventory | None,
    manager_discovery_complete: bool,
) -> ActionTargetResult:
    assert target.object_id is not None
    label = "Remove manager"
    if manager is not None and manager.has_manager and manager.display_name:
        label = f"Remove manager: {manager.display_name}"
    if not manager_discovery_complete or manager is None:
        return _uncertain(target, None, label, _MANAGER_UNVERIFIED)
    if not manager.has_manager:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    captured_manager_id = manager.object_id
    if not captured_manager_id:
        return _uncertain(target, None, label, _MANAGER_UNVERIFIED)
    current, current_complete = discover_manager(client, target.object_id)
    if not current_complete or current is None:
        return _uncertain(target, None, label, _MANAGER_UNVERIFIED)
    if not current.has_manager:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    current_id = current.object_id
    if not current_id:
        return _uncertain(target, None, label, _MANAGER_UNVERIFIED)
    if current_id.casefold() != captured_manager_id.casefold():
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=_MANAGER_CHANGED_AFTER_PREVIEW,
            requested_change=label,
        )
    path = f"/users/{quote(target.object_id, safe='')}/manager/$ref"
    try:
        result = mutation.delete_user_manager_reference(
            path,
            capability=GraphCapability.USER_MANAGER_READWRITE,
        )
    except GraphPermissionError as error:
        return _failed(target, _MANAGER_PERMISSION, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_manager_after_ambiguity(
            target, client, error.details.request_id, label, error.details.message
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if result.success or result.status == 204:
        return _verify_manager_removed(target, client, result.request_id, label)
    return _failed(target, "Manager removal failed.", result.request_id, label)


def execute_remove_enterprise_app(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    assignment: EnterpriseAppAssignmentInventory,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> ActionTargetResult:
    assert target.object_id is not None
    label = f"Remove Enterprise App: {assignment.display_name}"
    if not assignment.is_direct:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error="Only direct Enterprise App assignments can be removed.",
            requested_change=label,
        )
    present = _app_assignment_present(client, target.object_id, assignment.assignment_id)
    if present is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    if present is None:
        return _uncertain(target, None, label, _UNCERTAIN)
    path = (
        f"/users/{quote(target.object_id, safe='')}/appRoleAssignments/"
        f"{quote(assignment.assignment_id, safe='')}"
    )
    try:
        result = mutation.delete_user_app_role_assignment(
            path,
            capability=GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
        )
    except GraphPermissionError as error:
        return _failed(target, _APP_PERMISSION, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_app_after_ambiguity(
            target,
            client,
            assignment.assignment_id,
            error.details.request_id,
            label,
            error.details.message,
            sleep=sleep or time.sleep,
            clock=clock or time.monotonic,
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if result.success or result.status == 204:
        return _verify_app_removed(
            target,
            client,
            assignment.assignment_id,
            result.request_id,
            label,
            sleep=sleep or time.sleep,
            clock=clock or time.monotonic,
        )
    return _failed(target, "Enterprise app removal failed.", result.request_id, label)


def execute_remove_access_package(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    assignment: AccessPackageAssignmentInventory,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> ActionTargetResult:
    assert target.object_id is not None
    label = f"Remove Access Package: {assignment.display_name}"
    package_state = _package_delivered(client, target.object_id, assignment.assignment_id)
    if package_state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    if package_state is None:
        return _uncertain(target, None, label, _UNCERTAIN)
    path = "/identityGovernance/entitlementManagement/assignmentRequests"
    body = {
        "requestType": "adminRemove",
        "assignment": {"id": assignment.assignment_id},
    }
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            json_body=body,
        )
    except GraphPermissionError as error:
        return _failed(target, _PACKAGE_PERMISSION, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_package_after_ambiguity(
            target,
            client,
            assignment.assignment_id,
            error.details.request_id,
            label,
            error.details.message,
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if not result.success:
        return _failed(target, "Access Package removal failed.", result.request_id, label)
    initial_delay = clamp_retry_after_seconds(result.retry_after)
    return _verify_package_removed(
        target,
        client,
        assignment.assignment_id,
        result.request_id,
        label,
        post_known_success=True,
        sleep=sleep or time.sleep,
        clock=clock or time.monotonic,
        initial_delay_s=initial_delay,
    )


def execute_remove_direct_directory_role(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    assignment: DirectoryRoleAssignmentInventory,
) -> ActionTargetResult:
    label = f"Remove active role: {assignment.display_name}"
    present = _directory_role_present(client, target.object_id or "", assignment.assignment_id)
    if present is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    if present is None:
        return _uncertain(target, None, label, _UNCERTAIN)
    path = (
        "/roleManagement/directory/roleAssignments/"
        f"{quote(assignment.assignment_id, safe='')}"
    )
    try:
        result = mutation.delete_directory_role_assignment(
            path,
            capability=GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
        )
    except GraphPermissionError as error:
        return _failed(target, _ROLE_PERMISSION, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_directory_role_after_ambiguity(
            target,
            client,
            assignment.assignment_id,
            error.details.request_id,
            label,
            error.details.message,
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if result.success or result.status == 204:
        return _verify_directory_role_removed(
            target, client, assignment.assignment_id, result.request_id, label
        )
    return _failed(target, "Directory role removal failed.", result.request_id, label)


def execute_remove_eligible_directory_role(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    assignment: EligibleRoleAssignmentInventory,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> ActionTargetResult:
    assert target.object_id is not None
    label = f"Remove eligible role: {assignment.display_name}"
    if not assignment.app_scope_id and not assignment.directory_scope_id:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error="Eligible role scope is unknown; PIM removal was not attempted.",
            requested_change=label,
        )
    pre_state = _eligible_pre_mutation_state(client, target.object_id, assignment)
    if pre_state == "absent":
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    if pre_state == "changed":
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=_PIM_CHANGED_AFTER_PREVIEW,
            requested_change=label,
        )
    if pre_state == "unreadable":
        return _uncertain(target, None, label, _UNCERTAIN)
    path = "/roleManagement/directory/roleEligibilityScheduleRequests"
    body: dict[str, object] = {
        "action": "adminRemove",
        "principalId": target.object_id,
        "roleDefinitionId": assignment.role_definition_id,
        "justification": "Mono365 Offboarding - remove eligible role assignment",
    }
    if assignment.app_scope_id:
        body["appScopeId"] = assignment.app_scope_id
    else:
        body["directoryScopeId"] = assignment.directory_scope_id
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.ROLE_ELIGIBILITY_READWRITE,
            json_body=body,
        )
    except GraphPermissionError as error:
        return _failed(target, _PIM_PERMISSION, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_eligible_after_ambiguity(
            target,
            client,
            assignment,
            error.details.request_id,
            label,
            error.details.message,
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if not result.success:
        return _failed(target, "Eligible role removal failed.", result.request_id, label)
    initial_delay = clamp_retry_after_seconds(result.retry_after)
    return _verify_eligible_removed(
        target,
        client,
        assignment,
        result.request_id,
        label,
        post_known_success=True,
        sleep=sleep or time.sleep,
        clock=clock or time.monotonic,
        initial_delay_s=initial_delay,
    )


def _app_assignment_present(
    client: GraphClient,
    user_id: str,
    assignment_id: str,
) -> bool | None:
    apps, complete = discover_enterprise_apps(client, user_id)
    if not complete:
        return None
    for item in apps:
        if item.assignment_id == assignment_id:
            return item.is_direct
    return False


def _directory_role_present(
    client: GraphClient,
    user_id: str,
    assignment_id: str,
) -> bool | None:
    roles, complete, _error = discover_direct_directory_roles(client, user_id)
    if not complete:
        return None
    return any(item.assignment_id == assignment_id for item in roles)


def _package_delivered(
    client: GraphClient,
    user_id: str,
    assignment_id: str,
) -> bool | None:
    packages, complete, _error = discover_access_packages(client, user_id)
    if not complete:
        return None
    return any(item.assignment_id == assignment_id for item in packages)


def _eligible_present(
    client: GraphClient,
    user_id: str,
    assignment: EligibleRoleAssignmentInventory,
) -> bool | None:
    schedules, complete, _error = discover_eligible_directory_roles(client, user_id)
    if not complete:
        return None
    return any(item.schedule_id == assignment.schedule_id for item in schedules)


def _eligible_pre_mutation_state(
    client: GraphClient,
    user_id: str,
    captured: EligibleRoleAssignmentInventory,
) -> str:
    schedules, complete, _error = discover_eligible_directory_roles(client, user_id)
    if not complete:
        return "unreadable"
    live = next(
        (item for item in schedules if item.schedule_id == captured.schedule_id),
        None,
    )
    if live is None:
        return "absent"
    if live.role_definition_id != captured.role_definition_id:
        return "changed"
    if (live.app_scope_id or None) != (captured.app_scope_id or None):
        return "changed"
    if (live.directory_scope_id or None) != (captured.directory_scope_id or None):
        return "changed"
    return "ok"


def _verify_manager_removed(
    target: ActionTarget,
    client: GraphClient,
    request_id: str | None,
    label: str,
) -> ActionTargetResult:
    state = discover_manager(client, target.object_id or "")
    manager, complete = state
    if not complete or manager is None:
        return _uncertain(target, request_id, label)
    if not manager.has_manager:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFICATION_FAILED,
        safe_error="Manager relationship is still present.",
        request_id=request_id,
        requested_change=label,
    )


def _verify_manager_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    request_id: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    manager, complete = discover_manager(client, target.object_id or "")
    if complete and manager is not None and not manager.has_manager:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label, message)


def _verify_app_removed(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> ActionTargetResult:
    user_id = target.object_id or ""

    def _gone() -> bool:
        return _app_assignment_present(client, user_id, assignment_id) is False

    if poll_until(
        _gone,
        timeout_s=_APP_VERIFY_TIMEOUT_S,
        interval_s=_APP_VERIFY_INTERVAL_S,
        sleep=sleep,
        clock=clock,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    state = _app_assignment_present(client, user_id, assignment_id)
    if state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if state is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFICATION_FAILED,
            safe_error="Enterprise app assignment is still present.",
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label)


def _verify_app_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
    message: str,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> ActionTargetResult:
    user_id = target.object_id or ""

    def _gone() -> bool:
        return _app_assignment_present(client, user_id, assignment_id) is False

    if poll_until(
        _gone,
        timeout_s=_APP_VERIFY_TIMEOUT_S,
        interval_s=_APP_VERIFY_INTERVAL_S,
        sleep=sleep,
        clock=clock,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    state = _app_assignment_present(client, user_id, assignment_id)
    if state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label, message)


def _verify_package_removed(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
    *,
    post_known_success: bool,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    initial_delay_s: float = 0.0,
) -> ActionTargetResult:
    def _gone() -> bool:
        return _package_delivered(client, target.object_id or "", assignment_id) is False

    if poll_until(
        _gone,
        sleep=sleep,
        clock=clock,
        initial_delay_s=initial_delay_s,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    still = _package_delivered(client, target.object_id or "", assignment_id)
    if still is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if still is True and post_known_success:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.ACKNOWLEDGED_DELAYED,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label)


def _verify_package_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    still = _package_delivered(client, target.object_id or "", assignment_id)
    if still is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if still is True:
        return _uncertain(target, request_id, label, message)
    return _uncertain(target, request_id, label, message)


def _verify_directory_role_removed(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
) -> ActionTargetResult:
    state = _directory_role_present(client, target.object_id or "", assignment_id)
    if state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if state is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFICATION_FAILED,
            safe_error="Directory role assignment is still present.",
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label)


def _verify_directory_role_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    if _directory_role_present(client, target.object_id or "", assignment_id) is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label, message)


def _verify_eligible_removed(
    target: ActionTarget,
    client: GraphClient,
    assignment: EligibleRoleAssignmentInventory,
    request_id: str | None,
    label: str,
    *,
    post_known_success: bool,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    initial_delay_s: float = 0.0,
) -> ActionTargetResult:
    def _gone() -> bool:
        return _eligible_present(client, target.object_id or "", assignment) is False

    if poll_until(
        _gone,
        sleep=sleep,
        clock=clock,
        initial_delay_s=initial_delay_s,
    ):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    still = _eligible_present(client, target.object_id or "", assignment)
    if still is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if still is True and post_known_success:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.ACKNOWLEDGED_DELAYED,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label)


def _verify_eligible_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    assignment: EligibleRoleAssignmentInventory,
    request_id: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    still = _eligible_present(client, target.object_id or "", assignment)
    if still is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if still is True:
        return _uncertain(target, request_id, label, message)
    return _uncertain(target, request_id, label, message)


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    label: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
        requested_change=label,
    )


def _uncertain(
    target: ActionTarget,
    request_id: str | None,
    label: str,
    message: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error=message or _UNCERTAIN,
        request_id=request_id,
        requested_change=label,
    )
