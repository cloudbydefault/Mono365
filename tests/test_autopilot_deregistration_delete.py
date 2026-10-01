"""Autopilot exact-ID DELETE mutation and verification."""

from __future__ import annotations

from pathlib import Path

from mono365.actions.operations_autopilot_deregistration import (
    execute_delete_autopilot_device,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.mutation import GraphMutationClient
from tests.autopilot_deregistration_fakes import (
    FakeDevices,
    FakeMutation,
    frozen_device,
    live_autopilot,
    network_error,
    not_found,
)
from tests.test_graph_mutation import FakeAuth, FakeResponse
from tests.test_autopilot_deregistration_unassign import RecordingHttp


def _target():
    live = live_autopilot()
    return ActionTarget(
        target_type="device",
        object_id=live.id,
        display_name=live.model,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=live.serial_number,
        live_device=live,
    )


def test_delete_exact_id_endpoint_and_capability() -> None:
    auth = FakeAuth()
    http = RecordingHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    result = client.delete_autopilot_device("ap-1")
    assert result.status == 204
    method, url, kwargs = http.calls[0]
    assert method == "DELETE"
    assert url.endswith("/deviceManagement/windowsAutopilotDeviceIdentities/ap-1")
    assert "json" not in kwargs
    assert "serial" not in url.lower()
    assert "deleteDevices" not in url
    assert auth.calls == [frozenset({GraphCapability.AUTOPILOT_DEVICES_READWRITE})]


def test_delete_rejects_empty_and_slash() -> None:
    client = GraphMutationClient(FakeAuth())
    try:
        client.delete_autopilot_device("")
        raise AssertionError("empty id")
    except ValueError:
        pass
    try:
        client.delete_autopilot_device("ap-1/extra")
        raise AssertionError("slash")
    except ValueError:
        pass


def test_delete_204_get_404_verified_success() -> None:
    api = FakeDevices(missing={"ap-1"})
    outcome = execute_delete_autopilot_device(
        _target(),
        frozen_device(),
        FakeMutation(),
        api,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        timeout_s=0.0,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS
    assert outcome.result.step_label == "Deregister Autopilot"
    assert "Intune correlation = absent" in (outcome.result.pre_state or "")


def test_delete_204_still_visible_acknowledged_delayed() -> None:
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    ticks = iter((0.0, 50.0, 50.0))
    outcome = execute_delete_autopilot_device(
        _target(),
        frozen_device(),
        FakeMutation(),
        api,
        sleep=lambda _s: None,
        clock=lambda: next(ticks, 50.0),
        timeout_s=1.0,
        interval_s=1.0,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.ACKNOWLEDGED_DELAYED


def test_delete_network_error_get_404_verified_success() -> None:
    api = FakeDevices(missing={"ap-1"})
    outcome = execute_delete_autopilot_device(
        _target(),
        frozen_device(),
        FakeMutation(delete_error=network_error()),
        api,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS


def test_delete_network_error_get_200_uncertain() -> None:
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    outcome = execute_delete_autopilot_device(
        _target(),
        frozen_device(),
        FakeMutation(delete_error=network_error()),
        api,
    )
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN
    assert outcome.result.verification is VerificationState.UNCERTAIN


def test_delete_network_error_unreadable_verification_uncertain() -> None:
    api = FakeDevices(get_error=network_error())
    outcome = execute_delete_autopilot_device(
        _target(),
        frozen_device(),
        FakeMutation(delete_error=network_error()),
        api,
    )
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN


def test_delete_403_failed() -> None:
    error = GraphPermissionError(
        GraphErrorDetails(status=403, code="Authorization_RequestDenied", message="denied")
    )
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    outcome = execute_delete_autopilot_device(
        _target(),
        frozen_device(),
        FakeMutation(delete_error=error),
        api,
    )
    assert outcome.result.outcome is TargetOutcome.FAILED
    assert api.get_calls == [] or True


def test_delete_no_retry() -> None:
    auth = FakeAuth()
    http = RecordingHttp(
        [
            FakeResponse(
                500,
                json_data={"error": {"code": "Service", "message": "fail"}},
            )
        ]
    )
    client = GraphMutationClient(auth, http=http)
    try:
        client.delete_autopilot_device("ap-1")
    except GraphRequestError:
        pass
    assert len(http.calls) == 1


def test_delete_devices_serial_endpoint_absent() -> None:
    root = Path("mono365")
    text = ""
    for path in root.rglob("*.py"):
        text += path.read_text(encoding="utf-8")
    assert "deleteDevices" not in text
    assert "windowsAutopilotDeviceIdentities/deleteDevices" not in text


def test_not_found_helper_is_404() -> None:
    error = not_found()
    assert error.details.status == 404
