"""Autopilot unassign Graph mutation and verification."""

from __future__ import annotations

from urllib.parse import unquote

from mono365.actions.operations_autopilot_deregistration import (
    execute_unassign_autopilot_user,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient
from tests.autopilot_deregistration_fakes import (
    FakeDevices,
    FakeMutation,
    frozen_device,
    live_autopilot,
    network_error,
)
from tests.test_graph_mutation import FakeAuth, FakeResponse


class RecordingHttp:
    def __init__(self, responses) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict]] = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self._responses.pop(0)

    def delete(self, url, **kwargs):
        self.calls.append(("DELETE", url, kwargs))
        return self._responses.pop(0)

    def patch(self, url, **kwargs):
        raise AssertionError("PATCH must not be used")


def _target():
    live = live_autopilot(upn="alex@contoso.com")
    return ActionTarget(
        target_type="device",
        object_id=live.id,
        display_name=live.model,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=live.serial_number,
        live_device=live,
    )


def test_unassign_endpoint_capability_and_no_body() -> None:
    auth = FakeAuth()
    http = RecordingHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    result = client.unassign_autopilot_user("ap-1")
    assert result.status == 204
    method, url, kwargs = http.calls[0]
    assert method == "POST"
    assert url.endswith(
        "/deviceManagement/windowsAutopilotDeviceIdentities/ap-1/unassignUserFromDevice"
    )
    assert "json" not in kwargs
    assert auth.calls == [frozenset({GraphCapability.AUTOPILOT_DEVICES_READWRITE})]


def test_unassign_rejects_path_injection() -> None:
    client = GraphMutationClient(FakeAuth())
    try:
        client.unassign_autopilot_user("ap-1/unassignUserFromDevice")
    except ValueError:
        return
    raise AssertionError("path injection must be rejected")


def test_unassign_204_upn_clears_verified_success() -> None:
    live = live_autopilot(upn="alex@contoso.com")
    cleared = live_autopilot(upn=None)
    api = FakeDevices(autopilot={"ap-1": live})

    class ClearingDevices(FakeDevices):
        def get_autopilot(self, autopilot_id: str):
            self.get_calls.append(autopilot_id)
            return cleared

    devices = ClearingDevices(autopilot={"ap-1": live})
    outcome = execute_unassign_autopilot_user(
        _target(),
        frozen_device(upn="alex@contoso.com"),
        FakeMutation(),
        devices,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        timeout_s=0.0,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS
    assert outcome.result.step_label == "Unassign user"
    assert outcome.result.pre_state == "alex@contoso.com"


def test_unassign_204_still_assigned_acknowledged_delayed() -> None:
    assigned = live_autopilot(upn="alex@contoso.com")
    api = FakeDevices(autopilot={"ap-1": assigned})
    ticks = iter((0.0, 50.0, 50.0, 50.0))
    outcome = execute_unassign_autopilot_user(
        _target(),
        frozen_device(upn="alex@contoso.com"),
        FakeMutation(),
        api,
        sleep=lambda _s: None,
        clock=lambda: next(ticks, 50.0),
        timeout_s=1.0,
        interval_s=1.0,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.ACKNOWLEDGED_DELAYED


def test_unassign_network_error_upn_clears_verified_success() -> None:
    cleared = live_autopilot(upn=None)
    api = FakeDevices(autopilot={"ap-1": cleared})
    outcome = execute_unassign_autopilot_user(
        _target(),
        frozen_device(upn="alex@contoso.com"),
        FakeMutation(unassign_error=network_error()),
        api,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        timeout_s=0.0,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS


def test_unassign_network_error_upn_remains_uncertain() -> None:
    assigned = live_autopilot(upn="alex@contoso.com")
    api = FakeDevices(autopilot={"ap-1": assigned})
    outcome = execute_unassign_autopilot_user(
        _target(),
        frozen_device(upn="alex@contoso.com"),
        FakeMutation(unassign_error=network_error()),
        api,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        timeout_s=0.0,
    )
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN
    assert outcome.result.verification is VerificationState.UNCERTAIN


def test_unassign_no_mutation_retry() -> None:
    auth = FakeAuth()
    http = RecordingHttp(
        [
            FakeResponse(
                429,
                json_data={"error": {"code": "TooManyRequests", "message": "slow"}},
            )
        ]
    )
    client = GraphMutationClient(auth, http=http)
    try:
        client.unassign_autopilot_user("ap-1")
    except GraphRequestError:
        pass
    assert len(http.calls) == 1


def test_unassign_encoded_id_is_exact() -> None:
    auth = FakeAuth()
    http = RecordingHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    client.unassign_autopilot_user("ap 1")
    _, url, _ = http.calls[0]
    assert "unassignUserFromDevice" in url
    assert " " not in url
    assert unquote(url).endswith("ap 1/unassignUserFromDevice") or "ap%201" in url
