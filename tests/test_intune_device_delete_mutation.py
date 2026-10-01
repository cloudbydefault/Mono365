"""Intune exact-ID DELETE mutation and server-side verification."""

from __future__ import annotations

from pathlib import Path

from mono365.actions.intune_cleanup import IntuneDeleteEffect
from mono365.actions.intune_device_delete import (
    NETWORK_VERIFIED_DETAIL,
    RETIRE_SUCCESS_DETAIL,
    WIPE_SUCCESS_DETAIL,
)
from mono365.actions.operations_intune_device_delete import execute_delete_managed_device
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphRequestError
from mono365.actions.operations_intune_device_delete import MutationStopKind
from mono365.graph.mutation import GraphMutationClient
from tests.intune_device_delete_fakes import (
    FakeDevices,
    FakeMutation,
    frozen_device,
    frozen_wipe,
    live_android_wipe,
    live_managed,
    network_error,
)
from tests.test_graph_mutation import FakeAuth, FakeResponse
from tests.test_autopilot_deregistration_unassign import RecordingHttp


def _target(live=None):
    device = live or live_managed()
    return ActionTarget(
        target_type="device",
        object_id=device.id,
        display_name=device.device_name,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=device,
    )


def test_delete_exact_endpoint_capability_and_no_body() -> None:
    auth = FakeAuth()
    http = RecordingHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    result = client.delete_managed_device("md-1")
    assert result.status == 204
    method, url, kwargs = http.calls[0]
    assert method == "DELETE"
    assert url.endswith("/deviceManagement/managedDevices/md-1")
    assert "/wipe" not in url
    assert "/retire" not in url
    assert "json" not in kwargs
    assert auth.calls == [frozenset({GraphCapability.MANAGED_DEVICES_READWRITE})]


def test_delete_rejects_empty_and_slash() -> None:
    client = GraphMutationClient(FakeAuth())
    try:
        client.delete_managed_device("")
        raise AssertionError("empty id")
    except ValueError:
        pass
    try:
        client.delete_managed_device("md-1/wipe")
        raise AssertionError("slash")
    except ValueError:
        pass


def test_delete_no_blind_retry() -> None:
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
        client.delete_managed_device("md-1")
    except GraphRequestError:
        pass
    assert len(http.calls) == 1


def test_204_get_404_verified_success_retire_disclaimer() -> None:
    api = FakeDevices(missing={"md-1"})
    outcome = execute_delete_managed_device(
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
    assert outcome.result.safe_error == RETIRE_SUCCESS_DETAIL
    assert "client completion is not verified" in (outcome.result.safe_error or "")
    assert "retired successfully" not in (outcome.result.safe_error or "").casefold()


def test_wipe_success_disclaimer() -> None:
    live = live_android_wipe()
    api = FakeDevices(missing={live.id})
    outcome = execute_delete_managed_device(
        _target(live),
        frozen_wipe(),
        FakeMutation(),
        api,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        timeout_s=0.0,
    )
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS
    assert outcome.result.safe_error == WIPE_SUCCESS_DETAIL
    assert "factory-reset completion is not verified" in (outcome.result.safe_error or "")
    assert "wiped successfully" not in (outcome.result.safe_error or "").casefold()


def test_204_still_visible_acknowledged_delayed() -> None:
    api = FakeDevices(managed={"md-1": live_managed()})
    ticks = iter((0.0, 50.0, 50.0))
    outcome = execute_delete_managed_device(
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


def test_network_error_get_404_verified_success() -> None:
    api = FakeDevices(missing={"md-1"})
    mutation = FakeMutation(delete_error=network_error())
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS
    assert NETWORK_VERIFIED_DETAIL in (outcome.result.safe_error or "")
    assert mutation.delete_calls == ["md-1"]
    assert outcome.stop_kind is MutationStopKind.SYSTEMIC


def _request_error(status: int) -> GraphRequestError:
    return GraphRequestError(
        GraphErrorDetails(status=status, code="ServiceError", message=f"status {status}")
    )


def test_systemic_429_single_delete_no_retry() -> None:
    api = FakeDevices(managed={"md-1": live_managed()})
    mutation = FakeMutation(delete_error=_request_error(429))
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert mutation.delete_calls == ["md-1"]
    assert outcome.stop_kind is MutationStopKind.SYSTEMIC
    assert outcome.result.outcome is TargetOutcome.FAILED


def test_systemic_500_single_delete_no_retry() -> None:
    api = FakeDevices(managed={"md-1": live_managed()})
    mutation = FakeMutation(delete_error=_request_error(500))
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert mutation.delete_calls == ["md-1"]
    assert outcome.stop_kind is MutationStopKind.SYSTEMIC
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN


def test_systemic_503_single_delete_no_retry() -> None:
    api = FakeDevices(managed={"md-1": live_managed()})
    mutation = FakeMutation(delete_error=_request_error(503))
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert mutation.delete_calls == ["md-1"]
    assert outcome.stop_kind is MutationStopKind.SYSTEMIC


def test_systemic_503_get_404_verified_success_still_systemic_stop() -> None:
    api = FakeDevices(missing={"md-1"})
    mutation = FakeMutation(delete_error=_request_error(503))
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert mutation.delete_calls == ["md-1"]
    assert outcome.result.outcome is TargetOutcome.SUCCEEDED
    assert outcome.result.verification is VerificationState.VERIFIED_SUCCESS
    assert outcome.stop_kind is MutationStopKind.SYSTEMIC


def test_network_error_get_200_uncertain() -> None:
    api = FakeDevices(managed={"md-1": live_managed()})
    mutation = FakeMutation(delete_error=network_error())
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN
    assert outcome.result.verification is VerificationState.UNCERTAIN
    assert mutation.delete_calls == ["md-1"]


def test_network_error_unreadable_uncertain() -> None:
    api = FakeDevices(get_error=network_error())
    mutation = FakeMutation(delete_error=network_error())
    outcome = execute_delete_managed_device(
        _target(),
        frozen_device(),
        mutation,
        api,
    )
    assert outcome.result.outcome is TargetOutcome.UNCERTAIN
    assert mutation.delete_calls == ["md-1"]


def test_no_retry_in_ambiguity() -> None:
    api = FakeDevices(managed={"md-1": live_managed()})
    mutation = FakeMutation(delete_error=network_error())
    execute_delete_managed_device(_target(), frozen_device(), mutation, api)
    assert mutation.delete_calls == ["md-1"]


def test_source_has_no_explicit_wipe_retire_or_entra_delete() -> None:
    files = [
        Path("mono365/actions/operations_intune_device_delete.py"),
        Path("mono365/actions/intune_device_delete_execution.py"),
        Path("mono365/graph/mutation.py"),
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    assert "managedDevices/{quote" in Path("mono365/graph/mutation.py").read_text(
        encoding="utf-8"
    ) or "managedDevices/" in text
    assert "/wipe" not in Path("mono365/actions/operations_intune_device_delete.py").read_text(
        encoding="utf-8"
    )
    assert "/retire" not in Path("mono365/actions/operations_intune_device_delete.py").read_text(
        encoding="utf-8"
    )
    mutation = Path("mono365/graph/mutation.py").read_text(encoding="utf-8")
    assert "def delete_managed_device" in mutation
    assert "/deviceManagement/managedDevices/{quote(device_id, safe='')}/wipe" not in mutation
    assert "/deviceManagement/managedDevices/{quote(device_id, safe='')}/retire" not in mutation
    execution = Path("mono365/actions/intune_device_delete_execution.py").read_text(
        encoding="utf-8"
    )
    assert "delete_autopilot_device" not in execution
    assert "delete_managed_device" in execution


def test_delete_managed_device_does_not_call_entra_or_autopilot() -> None:
    auth = FakeAuth()
    http = RecordingHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    client.delete_managed_device("md-1")
    url = http.calls[0][1]
    assert "/devices/" not in url.split("managedDevices")[0] or url.endswith(
        "/deviceManagement/managedDevices/md-1"
    )
    assert "windowsAutopilotDeviceIdentities" not in url
    assert url.endswith("/deviceManagement/managedDevices/md-1")
    _ = IntuneDeleteEffect.RETIRE
