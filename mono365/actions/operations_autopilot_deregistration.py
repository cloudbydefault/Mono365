"""Per-device Autopilot unassign and exact-ID deregistration."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from enum import Enum

from mono365.actions.autopilot_deregistration import (
    AUTOPILOT_DEREGISTRATION_VERIFY_INTERVAL_SECONDS,
    AUTOPILOT_DEREGISTRATION_VERIFY_TIMEOUT_SECONDS,
    DELETE_DELAYED_DETAIL,
    STEP_DEREGISTER,
    STEP_UNASSIGN,
    SYSTEMIC_STOP_DETAIL,
    UNASSIGN_DELAYED_SKIP_DETAIL,
    AutopilotDeregistrationDevice,
    assigned_upn,
    delete_pre_state,
)
from mono365.actions.offboarding_poll import poll_until
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.devices import GraphDevices
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.mutation import GraphMutationClient

logger = logging.getLogger(__name__)

# Individual GETs may extend wall-clock slightly past the logical timeout,
# matching Access Package verification.


class MutationStopKind(str, Enum):
    NONE = "none"
    SYSTEMIC = "systemic"


class DeviceMutationOutcome:
    __slots__ = ("result", "stop_kind")

    def __init__(
        self,
        result: ActionTargetResult,
        *,
        stop_kind: MutationStopKind = MutationStopKind.NONE,
    ) -> None:
        self.result = result
        self.stop_kind = stop_kind


def execute_unassign_autopilot_user(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    mutation: GraphMutationClient,
    devices_api: GraphDevices,
    *,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
    timeout_s: float = AUTOPILOT_DEREGISTRATION_VERIFY_TIMEOUT_SECONDS,
    interval_s: float = AUTOPILOT_DEREGISTRATION_VERIFY_INTERVAL_SECONDS,
) -> DeviceMutationOutcome:
    sleeper = sleep or time.sleep
    ticker = clock or time.monotonic
    pre_state = device.current_user_principal_name
    try:
        accepted = mutation.unassign_autopilot_user(device.autopilot_id)
    except GraphNetworkError as error:
        return _unassign_after_network_ambiguity(
            target,
            device,
            devices_api,
            request_id=_request_id(error),
            pre_state=pre_state,
        )
    except (GraphAuthenticationExpiredError, GraphPermissionError, GraphNotConnectedError) as error:
        return DeviceMutationOutcome(
            _unassign_result(
                target,
                device,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.NOT_APPLICABLE,
                request_id=_request_id(error),
                pre_state=pre_state,
                safe_error=_safe_error(error),
            ),
            stop_kind=MutationStopKind.SYSTEMIC,
        )
    except GraphRequestError as error:
        return DeviceMutationOutcome(
            _unassign_result(
                target,
                device,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.NOT_APPLICABLE,
                request_id=_request_id(error),
                pre_state=pre_state,
                safe_error=_safe_error(error),
            )
        )
    logger.info(
        "Autopilot unassign accepted autopilot_id=%s serial=%s graph_request_id=%s",
        device.autopilot_id,
        device.serial_number,
        accepted.request_id,
    )
    return _verify_unassign(
        target,
        device,
        devices_api,
        request_id=accepted.request_id,
        pre_state=pre_state,
        known_success=True,
        sleep=sleeper,
        clock=ticker,
        timeout_s=timeout_s,
        interval_s=interval_s,
    )


def execute_delete_autopilot_device(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    mutation: GraphMutationClient,
    devices_api: GraphDevices,
    *,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
    timeout_s: float = AUTOPILOT_DEREGISTRATION_VERIFY_TIMEOUT_SECONDS,
    interval_s: float = AUTOPILOT_DEREGISTRATION_VERIFY_INTERVAL_SECONDS,
) -> DeviceMutationOutcome:
    sleeper = sleep or time.sleep
    ticker = clock or time.monotonic
    pre_state = delete_pre_state(device)
    try:
        accepted = mutation.delete_autopilot_device(device.autopilot_id)
    except GraphNetworkError as error:
        return _delete_after_network_ambiguity(
            target,
            device,
            devices_api,
            request_id=_request_id(error),
            pre_state=pre_state,
        )
    except (GraphAuthenticationExpiredError, GraphPermissionError, GraphNotConnectedError) as error:
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.NOT_APPLICABLE,
                request_id=_request_id(error),
                pre_state=pre_state,
                safe_error=_safe_error(error),
            ),
            stop_kind=MutationStopKind.SYSTEMIC,
        )
    except GraphRequestError as error:
        clarified = _delete_clarify_404_race(devices_api, device.autopilot_id)
        if clarified is False:
            logger.info(
                "Autopilot verification autopilot_id=%s present=false",
                device.autopilot_id,
            )
            return DeviceMutationOutcome(
                _delete_result(
                    target,
                    device,
                    outcome=TargetOutcome.SUCCEEDED,
                    verification=VerificationState.VERIFIED_SUCCESS,
                    request_id=_request_id(error),
                    pre_state=pre_state,
                )
            )
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.NOT_APPLICABLE,
                request_id=_request_id(error),
                pre_state=pre_state,
                safe_error=_safe_error(error),
            )
        )
    logger.info(
        "Autopilot deregistration accepted autopilot_id=%s serial=%s graph_request_id=%s",
        device.autopilot_id,
        device.serial_number,
        accepted.request_id,
    )
    return _verify_delete(
        target,
        device,
        devices_api,
        request_id=accepted.request_id,
        pre_state=pre_state,
        known_success=True,
        sleep=sleeper,
        clock=ticker,
        timeout_s=timeout_s,
        interval_s=interval_s,
    )


def skipped_delete_after_unassign_delay(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    *,
    request_id: str | None,
) -> ActionTargetResult:
    return _delete_result(
        target,
        device,
        outcome=TargetOutcome.SKIPPED,
        verification=VerificationState.NOT_APPLICABLE,
        request_id=request_id,
        pre_state=delete_pre_state(device),
        safe_error=UNASSIGN_DELAYED_SKIP_DETAIL,
    )


def skipped_remaining(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    *,
    step: str,
    request_id: str | None = None,
) -> ActionTargetResult:
    pre_state = (
        device.current_user_principal_name
        if step == STEP_UNASSIGN
        else delete_pre_state(device)
    )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SKIPPED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=SYSTEMIC_STOP_DETAIL,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=step,
        step_label=step,
    )


def no_change_already_deregistered(target: ActionTarget) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.NO_CHANGE,
        verification=VerificationState.NOT_APPLICABLE,
        pre_state="Already deregistered",
        requested_change="No change",
        step_label=STEP_DEREGISTER,
    )


def blocked_device_result(
    target: ActionTarget,
    *,
    step: str,
    message: str,
    pre_state: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        pre_state=pre_state,
        requested_change=step,
        step_label=step,
    )


def _verify_unassign(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    devices_api: GraphDevices,
    *,
    request_id: str | None,
    pre_state: str | None,
    known_success: bool,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    timeout_s: float,
    interval_s: float,
) -> DeviceMutationOutcome:
    holder: dict[str, bool | None] = {"cleared": None}

    def predicate() -> bool:
        state = _unassign_cleared(devices_api, device.autopilot_id)
        holder["cleared"] = state
        return state is True

    poll_until(
        predicate,
        timeout_s=timeout_s,
        interval_s=interval_s,
        sleep=sleep,
        clock=clock,
    )
    if holder["cleared"] is True:
        return DeviceMutationOutcome(
            _unassign_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=request_id,
                pre_state=pre_state,
            )
        )
    if holder["cleared"] is False and known_success:
        return DeviceMutationOutcome(
            _unassign_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
                request_id=request_id,
                pre_state=pre_state,
                safe_error=UNASSIGN_DELAYED_SKIP_DETAIL,
            )
        )
    return DeviceMutationOutcome(
        _unassign_result(
            target,
            device,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            request_id=request_id,
            pre_state=pre_state,
            safe_error="Autopilot user assignment could not be verified.",
        )
    )


def _verify_delete(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    devices_api: GraphDevices,
    *,
    request_id: str | None,
    pre_state: str | None,
    known_success: bool,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    timeout_s: float,
    interval_s: float,
) -> DeviceMutationOutcome:
    holder: dict[str, bool | None] = {"present": None}

    def predicate() -> bool:
        present = _autopilot_present(devices_api, device.autopilot_id)
        holder["present"] = present
        return present is False

    poll_until(
        predicate,
        timeout_s=timeout_s,
        interval_s=interval_s,
        sleep=sleep,
        clock=clock,
    )
    if holder["present"] is False:
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=request_id,
                pre_state=pre_state,
            )
        )
    if holder["present"] is True and known_success:
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.ACKNOWLEDGED_DELAYED,
                request_id=request_id,
                pre_state=pre_state,
                safe_error=DELETE_DELAYED_DETAIL,
            )
        )
    return DeviceMutationOutcome(
        _delete_result(
            target,
            device,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            request_id=request_id,
            pre_state=pre_state,
            safe_error="Autopilot deregistration could not be verified.",
        )
    )


def _unassign_after_network_ambiguity(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    devices_api: GraphDevices,
    *,
    request_id: str | None,
    pre_state: str | None,
) -> DeviceMutationOutcome:
    cleared = _unassign_cleared(devices_api, device.autopilot_id)
    if cleared is True:
        return DeviceMutationOutcome(
            _unassign_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=request_id,
                pre_state=pre_state,
            ),
            stop_kind=MutationStopKind.SYSTEMIC,
        )
    return DeviceMutationOutcome(
        _unassign_result(
            target,
            device,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            request_id=request_id,
            pre_state=pre_state,
            safe_error="Autopilot user unassignment result is uncertain.",
        ),
        stop_kind=MutationStopKind.SYSTEMIC,
    )


def _delete_after_network_ambiguity(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    devices_api: GraphDevices,
    *,
    request_id: str | None,
    pre_state: str | None,
) -> DeviceMutationOutcome:
    present = _autopilot_present(devices_api, device.autopilot_id)
    if present is False:
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=request_id,
                pre_state=pre_state,
            ),
            stop_kind=MutationStopKind.SYSTEMIC,
        )
    return DeviceMutationOutcome(
        _delete_result(
            target,
            device,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            request_id=request_id,
            pre_state=pre_state,
            safe_error="Autopilot deregistration result is uncertain.",
        ),
        stop_kind=MutationStopKind.SYSTEMIC,
    )


def _unassign_cleared(devices_api: GraphDevices, autopilot_id: str) -> bool | None:
    try:
        live = devices_api.get_autopilot(autopilot_id)
    except GraphNotFoundError:
        logger.info(
            "Autopilot verification autopilot_id=%s present=false",
            autopilot_id,
        )
        return True
    except _GRAPH_READ_ERRORS:
        return None
    logger.info(
        "Autopilot verification autopilot_id=%s present=true",
        autopilot_id,
    )
    return assigned_upn(live.user_principal_name) is None


def _autopilot_present(devices_api: GraphDevices, autopilot_id: str) -> bool | None:
    try:
        devices_api.get_autopilot(autopilot_id)
    except GraphNotFoundError:
        logger.info(
            "Autopilot verification autopilot_id=%s present=false",
            autopilot_id,
        )
        return False
    except _GRAPH_READ_ERRORS:
        return None
    logger.info(
        "Autopilot verification autopilot_id=%s present=true",
        autopilot_id,
    )
    return True


def _delete_clarify_404_race(devices_api: GraphDevices, autopilot_id: str) -> bool | None:
    return _autopilot_present(devices_api, autopilot_id)


def _unassign_result(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    *,
    outcome: TargetOutcome,
    verification: VerificationState,
    request_id: str | None,
    pre_state: str | None,
    safe_error: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=outcome,
        verification=verification,
        safe_error=safe_error,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=STEP_UNASSIGN,
        step_label=STEP_UNASSIGN,
    )


def _delete_result(
    target: ActionTarget,
    device: AutopilotDeregistrationDevice,
    *,
    outcome: TargetOutcome,
    verification: VerificationState,
    request_id: str | None,
    pre_state: str | None,
    safe_error: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=outcome,
        verification=verification,
        safe_error=safe_error,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=STEP_DEREGISTER,
        step_label=STEP_DEREGISTER,
    )


def _request_id(error: GraphRequestError) -> str | None:
    return error.details.request_id


def _safe_error(error: GraphRequestError) -> str:
    return error.details.message


_GRAPH_READ_ERRORS = (
    GraphNetworkError,
    GraphPermissionError,
    GraphAuthenticationExpiredError,
    GraphNotConnectedError,
    GraphRequestError,
)
