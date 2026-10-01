"""Per-operation Access Package assign/remove execution."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import AbstractSet

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageChangeKind,
    AccessPackageRemoveAssignment,
    operation_step_label,
    requested_change_label,
)
from mono365.actions.offboarding_poll import clamp_retry_after_seconds, poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.access_packages import (
    AccessPackageRequestInfo,
    discover_delivered_assignments_for_user,
    discover_matching_assignment_requests,
    normalize_request_state,
    request_is_in_progress,
    request_state_is_unknown,
)
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.mutation import GraphMutationClient

_VERIFY_TIMEOUT_S = 25.0
_VERIFY_INTERVAL_S = 2.0
_ADD_PERMISSION = (
    "Access Package assignment request was denied. Entitlement Management "
    "permission or administrator/catalog role may be insufficient."
)
_REMOVE_PERMISSION = (
    "Access Package removal request was denied. Entitlement Management "
    "permission or administrator/catalog role may be insufficient."
)
_TERMINAL_REQUEST_STATES = frozenset(
    {"deliveryfailed", "denied", "canceled"}
)


def execute_assign_access_package(
    target: ActionTarget,
    item: AccessPackageAssignItem,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> ActionTargetResult:
    user_id = target.object_id or ""
    label = requested_change_label(
        AccessPackageChangeKind.ASSIGN,
        package_name=item.display_name,
        package_id=item.access_package_id,
        policy_name=item.policy_display_name,
        policy_id=item.assignment_policy_id,
    )
    step = operation_step_label(
        AccessPackageChangeKind.ASSIGN,
        package_name=item.display_name,
    )

    delivered, complete, _error = discover_delivered_assignments_for_user(
        client,
        user_id,
    )
    if not complete:
        return _blocked(target, label, step, "Current assignments could not be read.")
    if any(
        row.access_package_id.casefold() == item.access_package_id.casefold()
        for row in delivered
    ):
        return _no_change(target, label, step)

    before_requests, req_complete, req_error = discover_matching_assignment_requests(
        client,
        target_id=user_id,
        access_package_id=item.access_package_id,
        assignment_policy_id=item.assignment_policy_id,
    )
    if req_error is not None or not req_complete:
        return _blocked(target, label, step, "Assignment requests could not be read.")
    before_ids = _request_ids(before_requests)
    if _has_active_request(before_requests):
        return _no_change(
            target,
            label,
            step,
            detail="Matching Access Package request is already in progress.",
        )

    try:
        result = mutation.admin_add_access_package(
            target_id=user_id,
            assignment_policy_id=item.assignment_policy_id,
            access_package_id=item.access_package_id,
        )
    except GraphPermissionError as error:
        return _failed(target, label, step, _ADD_PERMISSION, error.details.request_id)
    except GraphRequestError as error:
        return _failed(target, label, step, error.details.message, error.details.request_id)
    except GraphNetworkError as error:
        return _verify_add_after_network(
            target,
            client,
            item,
            user_id,
            before_ids,
            error.details.request_id,
            label,
            step,
            sleep=sleep or time.sleep,
            clock=clock or time.monotonic,
        )

    service_id = _service_request_id(result.payload)
    return _verify_add_after_success(
        target,
        client,
        item,
        user_id,
        before_ids,
        result.request_id,
        service_id,
        label,
        step,
        sleep=sleep or time.sleep,
        clock=clock or time.monotonic,
        initial_delay_s=clamp_retry_after_seconds(result.retry_after),
    )


def execute_remove_frozen_access_package(
    target: ActionTarget,
    frozen: AccessPackageRemoveAssignment | None,
    package_display_name: str,
    package_id: str,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> ActionTargetResult:
    label = requested_change_label(
        AccessPackageChangeKind.REMOVE,
        package_name=package_display_name,
        package_id=package_id,
        assignment_id=frozen.assignment_id if frozen else None,
    )
    step = operation_step_label(
        AccessPackageChangeKind.REMOVE,
        package_name=package_display_name,
    )
    if frozen is None:
        return _no_change(target, label, step)

    user_id = target.object_id or ""
    delivered, complete, _error = discover_delivered_assignments_for_user(
        client,
        user_id,
    )
    if not complete:
        return _blocked(target, label, step, "Current assignments could not be read.")
    match = next(
        (row for row in delivered if row.assignment_id == frozen.assignment_id),
        None,
    )
    if match is None:
        return _no_change(target, label, step)
    if (
        match.access_package_id.casefold() != frozen.access_package_id.casefold()
        or frozen.object_id.casefold() != user_id.casefold()
    ):
        return _blocked(target, label, step, "Frozen assignment no longer matches target.")

    try:
        result = mutation.admin_remove_access_package(
            assignment_id=frozen.assignment_id,
        )
    except GraphPermissionError as error:
        return _failed(target, label, step, _REMOVE_PERMISSION, error.details.request_id)
    except GraphRequestError as error:
        return _failed(target, label, step, error.details.message, error.details.request_id)
    except GraphNetworkError as error:
        return _verify_remove_after_network(
            target,
            client,
            frozen.assignment_id,
            error.details.request_id,
            label,
            step,
        )

    from mono365.actions.operations_offboarding_advanced import _verify_package_removed

    return _verify_package_removed(
        target,
        client,
        frozen.assignment_id,
        result.request_id,
        label,
        post_known_success=True,
        sleep=sleep or time.sleep,
        clock=clock or time.monotonic,
        initial_delay_s=clamp_retry_after_seconds(result.retry_after),
    )


def _verify_add_after_success(
    target: ActionTarget,
    client: GraphClient,
    item: AccessPackageAssignItem,
    user_id: str,
    before_ids: AbstractSet[str],
    request_id: str | None,
    service_id: str | None,
    label: str,
    step: str,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    initial_delay_s: float,
) -> ActionTargetResult:
    if _package_delivered(client, user_id, item.access_package_id):
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)

    def _poll() -> str:
        if _package_delivered(client, user_id, item.access_package_id):
            return "delivered"
        rows, complete, error = discover_matching_assignment_requests(
            client,
            target_id=user_id,
            access_package_id=item.access_package_id,
            assignment_policy_id=item.assignment_policy_id,
        )
        if error is not None or not complete:
            return "unreadable"
        tracked = _pick_tracked_request(rows, before_ids, service_id)
        if tracked is None:
            return "pending"
        state = normalize_request_state(tracked.state)
        if state in _TERMINAL_REQUEST_STATES:
            return f"terminal:{state}"
        if request_is_in_progress(tracked.state):
            return "active"
        if request_state_is_unknown(tracked.state):
            return "unreadable"
        return "pending"

    outcome = _poll_with_timeout(_poll, sleep=sleep, clock=clock, initial_delay_s=initial_delay_s)
    if outcome == "delivered":
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)
    if outcome == "active":
        return _succeeded(
            target,
            label,
            step,
            request_id,
            VerificationState.ACKNOWLEDGED_DELAYED,
            detail="Access Package request was accepted; delivery is still in progress.",
        )
    if outcome.startswith("terminal:"):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.VERIFICATION_FAILED,
            requested_change=step,
            safe_error=f"Access Package request ended in state {outcome.split(':', 1)[1]}.",
            request_id=request_id,
        )
    return _uncertain(target, label, step, request_id)


def _verify_add_after_network(
    target: ActionTarget,
    client: GraphClient,
    item: AccessPackageAssignItem,
    user_id: str,
    before_ids: AbstractSet[str],
    request_id: str | None,
    label: str,
    step: str,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> ActionTargetResult:
    if _package_delivered(client, user_id, item.access_package_id):
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)
    rows, complete, error = discover_matching_assignment_requests(
        client,
        target_id=user_id,
        access_package_id=item.access_package_id,
        assignment_policy_id=item.assignment_policy_id,
    )
    if error is not None or not complete:
        return _uncertain(target, label, step, request_id)
    new_rows = [row for row in rows if row.request_id not in before_ids]
    if not new_rows:
        return _uncertain(target, label, step, request_id)
    tracked = new_rows[0]
    if request_is_in_progress(tracked.state):
        return _succeeded(
            target,
            label,
            step,
            request_id,
            VerificationState.ACKNOWLEDGED_DELAYED,
            detail="Access Package request was accepted; delivery is still in progress.",
        )
    state = normalize_request_state(tracked.state)
    if state == "delivered":
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)
    if state in _TERMINAL_REQUEST_STATES:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.VERIFICATION_FAILED,
            requested_change=step,
            safe_error=f"Access Package request ended in state {state}.",
            request_id=request_id,
        )
    return _uncertain(target, label, step, request_id)


def _verify_remove_after_network(
    target: ActionTarget,
    client: GraphClient,
    assignment_id: str,
    request_id: str | None,
    label: str,
    step: str,
) -> ActionTargetResult:
    from mono365.actions.operations_offboarding_advanced import _package_delivered

    user_id = target.object_id or ""
    if _package_delivered(client, user_id, assignment_id) is False:
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)
    return _uncertain(target, label, step, request_id)


def _package_delivered(client: GraphClient, user_id: str, package_id: str) -> bool:
    rows, complete, _error = discover_delivered_assignments_for_user(client, user_id)
    if not complete:
        return False
    return any(row.access_package_id.casefold() == package_id.casefold() for row in rows)


def _poll_with_timeout(
    predicate: Callable[[], str],
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    initial_delay_s: float,
) -> str:
    if initial_delay_s > 0:
        sleep(initial_delay_s)
    deadline = clock() + _VERIFY_TIMEOUT_S
    last = predicate()
    if last in {"delivered", "active", "unreadable"} or last.startswith("terminal:"):
        return last
    while clock() < deadline:
        sleep(_VERIFY_INTERVAL_S)
        last = predicate()
        if last in {"delivered", "active", "unreadable"} or last.startswith("terminal:"):
            return last
    return last


def _pick_tracked_request(
    rows: tuple[AccessPackageRequestInfo, ...],
    before_ids: AbstractSet[str],
    service_id: str | None,
) -> AccessPackageRequestInfo | None:
    if service_id:
        for row in rows:
            if row.request_id == service_id:
                return row
    for row in rows:
        if row.request_id not in before_ids:
            return row
    return None


def _request_ids(rows: tuple[AccessPackageRequestInfo, ...]) -> frozenset[str]:
    return frozenset(row.request_id for row in rows)


def _has_active_request(rows: tuple[AccessPackageRequestInfo, ...]) -> bool:
    for row in rows:
        if request_is_in_progress(row.state):
            return True
        if request_state_is_unknown(row.state):
            return True
    return False


def _service_request_id(payload: dict[str, object] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("id")
    return value if isinstance(value, str) and value else None


def _no_change(
    target: ActionTarget,
    label: str,
    step: str,
    *,
    detail: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.NO_CHANGE,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=step,
        safe_error=detail,
    )


def _blocked(
    target: ActionTarget,
    label: str,
    step: str,
    message: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=step,
        safe_error=message,
    )


def _failed(
    target: ActionTarget,
    label: str,
    step: str,
    message: str,
    request_id: str | None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=step,
        safe_error=message,
        request_id=request_id,
    )


def _succeeded(
    target: ActionTarget,
    label: str,
    step: str,
    request_id: str | None,
    verification: VerificationState,
    *,
    detail: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=verification,
        requested_change=step,
        safe_error=detail,
        request_id=request_id,
    )


def _uncertain(
    target: ActionTarget,
    label: str,
    step: str,
    request_id: str | None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        requested_change=step,
        request_id=request_id,
    )
