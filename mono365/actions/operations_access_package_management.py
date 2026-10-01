"""Per-operation Access Package assign/remove execution."""

from __future__ import annotations

import logging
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
    get_access_package_assignment_request,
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

logger = logging.getLogger(__name__)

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
_UNKNOWN_REQUEST_STATE = (
    "Matching Access Package request state could not be interpreted safely."
)
_DELAYED_DETAIL = (
    "Access Package request was accepted; delivery is still in progress."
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
    if _has_unknown_request(before_requests):
        return _blocked(target, label, step, _UNKNOWN_REQUEST_STATE)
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
    except GraphNetworkError as error:
        return _verify_add(
            target,
            client,
            item,
            user_id,
            before_ids,
            error.details.request_id,
            None,
            label,
            step,
            sleep=sleep or time.sleep,
            clock=clock or time.monotonic,
            require_new_evidence=True,
        )
    except GraphPermissionError as error:
        return _failed(target, label, step, _ADD_PERMISSION, error.details.request_id)
    except GraphRequestError as error:
        return _failed(target, label, step, error.details.message, error.details.request_id)

    service_id = _service_request_id(result.payload)
    logger.info(
        "Access package adminAdd accepted graph_request_id=%s service_request_id=%s",
        result.request_id,
        service_id,
    )
    return _verify_add(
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
        require_new_evidence=False,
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
    if frozen.object_id.casefold() != user_id.casefold():
        return _blocked(
            target,
            label,
            step,
            "Frozen assignment no longer matches the expected user.",
        )
    if match.access_package_id.casefold() != frozen.access_package_id.casefold():
        return _blocked(
            target,
            label,
            step,
            "Frozen assignment no longer matches the expected package.",
        )

    try:
        result = mutation.admin_remove_access_package(
            assignment_id=frozen.assignment_id,
        )
    except GraphNetworkError as error:
        return _verify_remove_after_network(
            target,
            client,
            frozen.assignment_id,
            error.details.request_id,
            label,
            step,
        )
    except GraphPermissionError as error:
        return _failed(target, label, step, _REMOVE_PERMISSION, error.details.request_id)
    except GraphRequestError as error:
        return _failed(target, label, step, error.details.message, error.details.request_id)

    from mono365.actions.operations_offboarding_advanced import _verify_package_removed

    verified = _verify_package_removed(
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
    return ActionTargetResult(
        target=verified.target,
        outcome=verified.outcome,
        verification=verified.verification,
        safe_error=verified.safe_error,
        request_id=verified.request_id,
        pre_state=verified.pre_state,
        requested_change=label,
        step_label=step,
    )


def _verify_add(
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
    require_new_evidence: bool,
    initial_delay_s: float = 0.0,
) -> ActionTargetResult:
    last_state = "pending"

    def _record(state: str, *, delivered: bool | None) -> str:
        nonlocal last_state
        last_state = state
        logger.info(
            "Access package verification service_request_id=%s delivered=%s request_state=%s",
            service_id,
            delivered,
            state,
        )
        return state

    def _from_tracked(
        tracked: AccessPackageRequestInfo,
        delivery: bool | None,
    ) -> str:
        state = normalize_request_state(tracked.state)
        _record(tracked.state, delivered=False if delivery is False else None)
        if state == "delivered":
            return "delivered"
        if state in _TERMINAL_REQUEST_STATES:
            return f"terminal:{state}"
        if request_is_in_progress(tracked.state):
            return "active"
        if request_state_is_unknown(tracked.state):
            return "unreadable"
        return "pending"

    def _probe() -> str:
        delivery = _assignment_delivery_state(client, user_id, item.access_package_id)
        if delivery is True:
            return _record("delivered", delivered=True)

        if service_id and not require_new_evidence:
            tracked, complete, error = get_access_package_assignment_request(
                client,
                service_id,
                default_package_id=item.access_package_id,
            )
            if error is not None or not complete:
                return _record("unreadable", delivered=False if delivery is False else None)
            if tracked is None:
                return _record("pending", delivered=False if delivery is False else None)
            return _from_tracked(tracked, delivery)

        rows, complete, error = discover_matching_assignment_requests(
            client,
            target_id=user_id,
            access_package_id=item.access_package_id,
            assignment_policy_id=item.assignment_policy_id,
        )
        if error is not None or not complete:
            return _record("unreadable", delivered=False if delivery is False else None)
        tracked, ambiguous = _select_tracked_request(
            rows,
            before_ids,
            service_id,
            require_new_evidence=require_new_evidence,
        )
        if ambiguous:
            return _record("unreadable", delivered=False if delivery is False else None)
        if delivery is None and tracked is None:
            return _record("unreadable", delivered=None)
        if tracked is None:
            return _record("pending", delivered=False if delivery is False else None)
        return _from_tracked(tracked, delivery)

    outcome = _poll_add_verification(
        _probe,
        sleep=sleep,
        clock=clock,
        initial_delay_s=initial_delay_s,
    )
    if outcome in {"active", "pending"}:
        logger.info(
            "Access package verification timeout service_request_id=%s final_state=%s",
            service_id,
            last_state,
        )
    if outcome == "delivered":
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)
    if outcome == "active":
        return _succeeded(
            target,
            label,
            step,
            request_id,
            VerificationState.ACKNOWLEDGED_DELAYED,
            detail=_DELAYED_DETAIL,
        )
    if outcome.startswith("terminal:"):
        state = outcome.split(":", 1)[1]
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.VERIFICATION_FAILED,
            requested_change=label,
            step_label=step,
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
    present = _package_delivered(client, user_id, assignment_id)
    if present is False:
        return _succeeded(target, label, step, request_id, VerificationState.VERIFIED_SUCCESS)
    return _uncertain(target, label, step, request_id)


def _assignment_delivery_state(
    client: GraphClient,
    user_id: str,
    package_id: str,
) -> bool | None:
    rows, complete, _error = discover_delivered_assignments_for_user(client, user_id)
    if not complete:
        return None
    return any(row.access_package_id.casefold() == package_id.casefold() for row in rows)


def _poll_add_verification(
    probe: Callable[[], str],
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    initial_delay_s: float,
) -> str:
    # Logical timeout is 25s between probes. Individual Graph GETs have their own
    # network timeout, so wall-clock duration can exceed this window.
    if initial_delay_s > 0:
        sleep(initial_delay_s)
    deadline = clock() + _VERIFY_TIMEOUT_S
    last_reliable_active = False
    while True:
        outcome = probe()
        if (
            outcome == "delivered"
            or outcome == "unreadable"
            or outcome.startswith("terminal:")
        ):
            return outcome
        if outcome == "active":
            last_reliable_active = True
        remaining = deadline - clock()
        if remaining <= 0:
            break
        sleep(min(_VERIFY_INTERVAL_S, remaining))
    return "active" if last_reliable_active else "pending"


def _select_tracked_request(
    rows: tuple[AccessPackageRequestInfo, ...],
    before_ids: AbstractSet[str],
    service_id: str | None,
    *,
    require_new_evidence: bool,
) -> tuple[AccessPackageRequestInfo | None, bool]:
    if service_id:
        for row in rows:
            if row.request_id == service_id:
                return row, False
        if require_new_evidence:
            return None, False
        return None, False
    new_rows = [row for row in rows if row.request_id not in before_ids]
    if len(new_rows) > 1:
        return None, True
    if len(new_rows) == 1:
        return new_rows[0], False
    if require_new_evidence:
        return None, False
    return None, False


def _request_ids(rows: tuple[AccessPackageRequestInfo, ...]) -> frozenset[str]:
    return frozenset(row.request_id for row in rows)


def _has_active_request(rows: tuple[AccessPackageRequestInfo, ...]) -> bool:
    return any(request_is_in_progress(row.state) for row in rows)


def _has_unknown_request(rows: tuple[AccessPackageRequestInfo, ...]) -> bool:
    return any(request_state_is_unknown(row.state) for row in rows)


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
        requested_change=label,
        step_label=step,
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
        requested_change=label,
        step_label=step,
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
        requested_change=label,
        step_label=step,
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
        requested_change=label,
        step_label=step,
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
        requested_change=label,
        step_label=step,
        request_id=request_id,
    )
