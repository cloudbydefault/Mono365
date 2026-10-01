"""Autopilot deregistration batch execution order and containment."""

from __future__ import annotations

from mono365.actions.autopilot_deregistration import AutopilotDeregistrationScope
from mono365.actions.autopilot_deregistration_execution import (
    execute_deregister_autopilot_scope,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from tests.autopilot_deregistration_fakes import (
    FakeDevices,
    FakeMutation,
    frozen_device,
    live_autopilot,
    network_error,
)

TENANT = "tenant-1"


def _target(device, live=None) -> ActionTarget:
    row = live or live_autopilot(device.autopilot_id, serial=device.serial_number)
    return ActionTarget(
        target_type="device",
        object_id=device.autopilot_id,
        display_name=device.model,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=row,
    )


def test_three_devices_preserve_order() -> None:
    devices = (
        frozen_device("ap-a", serial="SNA"),
        frozen_device("ap-b", serial="SNB"),
        frozen_device("ap-c", serial="SNC"),
    )
    lives = {
        "ap-a": live_autopilot("ap-a", serial="SNA"),
        "ap-b": live_autopilot("ap-b", serial="SNB"),
        "ap-c": live_autopilot("ap-c", serial="SNC"),
    }
    api = FakeDevices(autopilot=lives)
    mutation = FakeMutation()
    api.missing = {"ap-a", "ap-b", "ap-c"}
    # Gate reads live objects; verification 404s after delete. Use a two-phase fake.

    class GateThenMissing(FakeDevices):
        def __init__(self) -> None:
            super().__init__(autopilot=dict(lives))
            self._deleted: set[str] = set()

        def get_autopilot(self, autopilot_id: str):
            self.get_calls.append(autopilot_id)
            if autopilot_id in self._deleted:
                from tests.autopilot_deregistration_fakes import not_found

                raise not_found()
            return self.autopilot[autopilot_id]

    class TrackingMutation(FakeMutation):
        def delete_autopilot_device(self, autopilot_id: str):
            devices_api._deleted.add(autopilot_id)
            return super().delete_autopilot_device(autopilot_id)

    devices_api = GateThenMissing()
    mutation = TrackingMutation()
    scope = AutopilotDeregistrationScope(
        tenant_id=TENANT,
        devices=devices,
        graph_generation=1,
    )
    results = execute_deregister_autopilot_scope(
        tuple(_target(item, lives[item.autopilot_id]) for item in devices),
        scope,
        mutation,
        devices_api,
        session_tenant_id=TENANT,
        graph_generation=1,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["ap-a", "ap-b", "ap-c"]
    assert [row.target.object_id for row in results] == ["ap-a", "ap-b", "ap-c"]
    assert all(row.outcome is TargetOutcome.SUCCEEDED for row in results)


def test_unassigned_device_one_result() -> None:
    device = frozen_device()
    live = live_autopilot()

    class AfterDelete(FakeDevices):
        def __init__(self) -> None:
            super().__init__(autopilot={"ap-1": live})
            self.deleted = False

        def get_autopilot(self, autopilot_id: str):
            self.get_calls.append(autopilot_id)
            if self.deleted:
                from tests.autopilot_deregistration_fakes import not_found

                raise not_found()
            return self.autopilot[autopilot_id]

    class Mut(FakeMutation):
        def delete_autopilot_device(self, autopilot_id: str):
            api.deleted = True
            return super().delete_autopilot_device(autopilot_id)

    api = AfterDelete()
    mutation = Mut()
    scope = AutopilotDeregistrationScope(
        tenant_id=TENANT, devices=(device,), graph_generation=1
    )
    results = execute_deregister_autopilot_scope(
        (_target(device, live),),
        scope,
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.unassign_calls == []
    assert mutation.delete_calls == ["ap-1"]
    assert len(results) == 1


def test_assigned_device_unassign_then_delete() -> None:
    device = frozen_device(upn="alex@contoso.com")
    live = live_autopilot(upn="alex@contoso.com")

    class State(FakeDevices):
        def __init__(self) -> None:
            super().__init__(autopilot={"ap-1": live})
            self.unassigned = False
            self.deleted = False

        def get_autopilot(self, autopilot_id: str):
            self.get_calls.append(autopilot_id)
            if self.deleted:
                from tests.autopilot_deregistration_fakes import not_found

                raise not_found()
            if self.unassigned:
                return live_autopilot(upn=None)
            return self.autopilot[autopilot_id]

    class Mut(FakeMutation):
        def unassign_autopilot_user(self, autopilot_id: str):
            api.unassigned = True
            return super().unassign_autopilot_user(autopilot_id)

        def delete_autopilot_device(self, autopilot_id: str):
            api.deleted = True
            return super().delete_autopilot_device(autopilot_id)

    api = State()
    mutation = Mut()
    scope = AutopilotDeregistrationScope(
        tenant_id=TENANT, devices=(device,), graph_generation=1
    )
    results = execute_deregister_autopilot_scope(
        (_target(device, live),),
        scope,
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.unassign_calls == ["ap-1"]
    assert mutation.delete_calls == ["ap-1"]
    assert [row.step_label for row in results] == ["Unassign user", "Deregister Autopilot"]
    assert all(row.outcome is TargetOutcome.SUCCEEDED for row in results)
    assert all(row.verification is VerificationState.VERIFIED_SUCCESS for row in results)


def test_unassign_delayed_skips_delete() -> None:
    device = frozen_device(upn="alex@contoso.com")
    live = live_autopilot(upn="alex@contoso.com")
    api = FakeDevices(autopilot={"ap-1": live})
    mutation = FakeMutation()
    ticks = iter((0.0, 0.0, 80.0, 80.0, 80.0, 80.0))
    scope = AutopilotDeregistrationScope(
        tenant_id=TENANT, devices=(device,), graph_generation=1
    )
    results = execute_deregister_autopilot_scope(
        (_target(device, live),),
        scope,
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
        sleep=lambda _s: None,
        clock=lambda: next(ticks, 80.0),
    )
    assert mutation.unassign_calls == ["ap-1"]
    assert mutation.delete_calls == []
    assert results[0].verification is VerificationState.ACKNOWLEDGED_DELAYED
    assert results[1].outcome is TargetOutcome.SKIPPED
    assert "not attempted" in (results[1].safe_error or "")


def test_systemic_network_failure_stops_new_mutations() -> None:
    first = frozen_device("ap-1", serial="SN001")
    second = frozen_device("ap-2", serial="SN002")
    lives = {
        "ap-1": live_autopilot("ap-1", serial="SN001"),
        "ap-2": live_autopilot("ap-2", serial="SN002"),
    }

    class AfterFirstDelete(FakeDevices):
        def __init__(self) -> None:
            super().__init__(autopilot=dict(lives))
            self.deleted: set[str] = set()

        def get_autopilot(self, autopilot_id: str):
            self.get_calls.append(autopilot_id)
            if autopilot_id in self.deleted:
                from tests.autopilot_deregistration_fakes import not_found

                raise not_found()
            return self.autopilot[autopilot_id]

    class Mut(FakeMutation):
        def delete_autopilot_device(self, autopilot_id: str):
            self.delete_calls.append(autopilot_id)
            if autopilot_id == "ap-2":
                raise network_error()
            api.deleted.add(autopilot_id)
            return self.delete_result

    api = AfterFirstDelete()
    mutation = Mut()
    third = frozen_device("ap-3", serial="SN003")
    lives["ap-3"] = live_autopilot("ap-3", serial="SN003")
    api.autopilot["ap-3"] = lives["ap-3"]
    devices = (first, second, third)
    scope = AutopilotDeregistrationScope(
        tenant_id=TENANT, devices=devices, graph_generation=1
    )
    results = execute_deregister_autopilot_scope(
        tuple(_target(item, lives[item.autopilot_id]) for item in devices),
        scope,
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["ap-1", "ap-2"]
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.UNCERTAIN
    assert results[2].outcome is TargetOutcome.SKIPPED
    assert "unreliable" in (results[2].safe_error or "")


def test_gate_failure_zero_mutations() -> None:
    device = frozen_device()
    live = live_autopilot(serial="DRIFT")
    api = FakeDevices(autopilot={"ap-1": live})
    mutation = FakeMutation()
    scope = AutopilotDeregistrationScope(
        tenant_id=TENANT, devices=(device,), graph_generation=1
    )
    results = execute_deregister_autopilot_scope(
        (_target(device, live),),
        scope,
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert mutation.delete_calls == []
    assert mutation.unassign_calls == []
    assert results[0].outcome is TargetOutcome.BLOCKED
