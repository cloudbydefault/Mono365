"""Exact-ID Intune managed-device DELETE with server-side 404 verification."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from enum import Enum

from mono365.actions.intune_cleanup import IntuneDeleteEffect
from mono365.actions.intune_device_delete import (
    DELETE_DELAYED_DETAIL,
    INTUNE_DELETE_VERIFY_INTERVAL_SECONDS,
    INTUNE_DELETE_VERIFY_TIMEOUT_SECONDS,
    NETWORK_VERIFIED_DETAIL,
    STEP_DELETE,
    SYSTEMIC_STOP_DETAIL,
    IntuneDeviceDeleteTarget,
    delete_pre_state,
    requested_change_label,
    success_detail,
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

# Individual Graph GETs may extend wall-clock slightly past the logical timeout.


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


def execute_delete_managed_device(
    target: ActionTarget,
    device: IntuneDeviceDeleteTarget,
    mutation: GraphMutationClient,
    devices_api: GraphDevices,
    *,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
    timeout_s: float = INTUNE_DELETE_VERIFY_TIMEOUT_SECONDS,
    interval_s: float = INTUNE_DELETE_VERIFY_INTERVAL_SECONDS,
) -> DeviceMutationOutcome:
    sleeper = sleep or time.sleep
    ticker = clock or time.monotonic
    pre_state = delete_pre_state(device)
    try:
        accepted = mutation.delete_managed_device(device.managed_device_id)
    except GraphNetworkError as error:
        return _delete_after_network_ambiguity(
            target,
            device,
            devices_api,
            request_id=_request_id(error),
            pre_state=pre_state,
        )
    except (
        GraphAuthenticationExpiredError,
        GraphPermissionError,
        GraphNotConnectedError,
    ) as error:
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
        if _is_systemic_request_error(error):
            return _delete_after_systemic_request_error(
                target,
                device,
                devices_api,
                request_id=_request_id(error),
                pre_state=pre_state,
                error=error,
            )
        clarified = _managed_present(devices_api, device.managed_device_id)
        if clarified is False:
            logger.info(
                "Intune delete verification managed_device_id=%s present=false",
                device.managed_device_id,
            )
            return DeviceMutationOutcome(
                _delete_result(
                    target,
                    device,
                    outcome=TargetOutcome.SUCCEEDED,
                    verification=VerificationState.VERIFIED_SUCCESS,
                    request_id=_request_id(error),
                    pre_state=pre_state,
                    safe_error=success_detail(device.effect),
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
        "Intune managed-device delete accepted managed_device_id=%s serial=%s "
        "expected_effect=%s graph_request_id=%s",
        device.managed_device_id,
        device.serial_number,
        device.effect.value,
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


def skipped_remaining(
    target: ActionTarget,
    device: IntuneDeviceDeleteTarget,
    *,
    request_id: str | None = None,
) -> ActionTargetResult:
    return _delete_result(
        target,
        device,
        outcome=TargetOutcome.SKIPPED,
        verification=VerificationState.NOT_APPLICABLE,
        request_id=request_id,
        pre_state=delete_pre_state(device),
        safe_error=SYSTEMIC_STOP_DETAIL,
    )


def no_change_already_removed(target: ActionTarget) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.NO_CHANGE,
        verification=VerificationState.NOT_APPLICABLE,
        pre_state="Already removed from Intune",
        requested_change="No change",
        step_label=STEP_DELETE,
    )


def blocked_device_result(
    target: ActionTarget,
    *,
    message: str,
    pre_state: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        pre_state=pre_state,
        requested_change=STEP_DELETE,
        step_label=STEP_DELETE,
    )


def _verify_delete(
    target: ActionTarget,
    device: IntuneDeviceDeleteTarget,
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
        present = _managed_present(devices_api, device.managed_device_id)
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
                safe_error=success_detail(device.effect),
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
            safe_error="Intune managed-device deletion could not be verified.",
        )
    )


def _is_systemic_request_error(error: GraphRequestError) -> bool:
    status = error.details.status
    return status == 429 or (status is not None and 500 <= status <= 599)


def _delete_after_systemic_request_error(
    target: ActionTarget,
    device: IntuneDeviceDeleteTarget,
    devices_api: GraphDevices,
    *,
    request_id: str | None,
    pre_state: str | None,
    error: GraphRequestError,
) -> DeviceMutationOutcome:
    present = _managed_present(devices_api, device.managed_device_id)
    if present is False:
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=request_id,
                pre_state=pre_state,
                safe_error=success_detail(device.effect),
            ),
            stop_kind=MutationStopKind.SYSTEMIC,
        )
    if present is True:
        if error.details.status == 429:
            return DeviceMutationOutcome(
                _delete_result(
                    target,
                    device,
                    outcome=TargetOutcome.FAILED,
                    verification=VerificationState.NOT_APPLICABLE,
                    request_id=request_id,
                    pre_state=pre_state,
                    safe_error=_safe_error(error),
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
                safe_error=_safe_error(error),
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
            safe_error="Intune managed-device deletion could not be verified.",
        ),
        stop_kind=MutationStopKind.SYSTEMIC,
    )


def _delete_after_network_ambiguity(
    target: ActionTarget,
    device: IntuneDeviceDeleteTarget,
    devices_api: GraphDevices,
    *,
    request_id: str | None,
    pre_state: str | None,
) -> DeviceMutationOutcome:
    present = _managed_present(devices_api, device.managed_device_id)
    if present is False:
        return DeviceMutationOutcome(
            _delete_result(
                target,
                device,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                request_id=request_id,
                pre_state=pre_state,
                safe_error=success_detail(device.effect, interrupted=True),
            ),
            stop_kind=MutationStopKind.SYSTEMIC,
        )
    detail = (
        "Intune managed-device deletion result is uncertain."
        if present is True
        else "Intune managed-device deletion could not be verified."
    )
    return DeviceMutationOutcome(
        _delete_result(
            target,
            device,
            outcome=TargetOutcome.UNCERTAIN,
            verification=VerificationState.UNCERTAIN,
            request_id=request_id,
            pre_state=pre_state,
            safe_error=detail,
        ),
        stop_kind=MutationStopKind.SYSTEMIC,
    )


def _managed_present(devices_api: GraphDevices, managed_device_id: str) -> bool | None:
    try:
        devices_api.get_managed(managed_device_id)
    except GraphNotFoundError:
        logger.info(
            "Intune delete verification managed_device_id=%s present=false",
            managed_device_id,
        )
        return False
    except _GRAPH_READ_ERRORS:
        return None
    logger.info(
        "Intune delete verification managed_device_id=%s present=true",
        managed_device_id,
    )
    return True


def _delete_result(
    target: ActionTarget,
    device: IntuneDeviceDeleteTarget,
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
        requested_change=requested_change_label(device),
        step_label=STEP_DELETE,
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

# Keep IntuneDeleteEffect imported for type checkers / callers.
_ = IntuneDeleteEffect
_ = NETWORK_VERIFIED_DETAIL
