"""Intune delete preview preparation — exact ID, serial/effect/eligibility."""

from __future__ import annotations

import pytest

from mono365.actions.intune_cleanup import AutopilotMatchEvidence, IntuneDeleteEffect
from mono365.actions.intune_device_delete import (
    EFFECT_CHANGED_MESSAGE,
    ELIGIBILITY_CHANGED_MESSAGE,
    IDENTITY_CHANGED_MESSAGE,
)
from mono365.actions.intune_device_delete_prepare import (
    build_intune_device_delete_scope,
)
from mono365.graph.capabilities import GraphCapability
from tests.intune_device_delete_fakes import (
    TENANT,
    candidate,
    live_android_wipe,
    live_autopilot,
    live_managed,
    network_error,
    wipe_candidate,
)

READ = frozenset({GraphCapability.AUTOPILOT_DEVICES_READ})


def test_prepare_rereads_exact_managed_ids() -> None:
    api = FakeWrap(
        live_managed("md-1"),
        live_managed("md-2", serial="SN002", name="DESK"),
    )
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1"), candidate("md-2", serial="SN002")),
        graph_generation=4,
    )
    assert api.get_calls == ["md-1", "md-2"]
    assert [row.managed_device_id for row in prepared.scope.devices] == ["md-1", "md-2"]
    assert prepared.scope.graph_generation == 4
    assert prepared.scope.effect is IntuneDeleteEffect.RETIRE


def test_prepare_preserves_selection_order() -> None:
    api = FakeWrap(
        live_managed("md-b", serial="SNB"),
        live_managed("md-a", serial="SNA"),
        live_managed("md-c", serial="SNC"),
    )
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(
            candidate("md-b", serial="SNB"),
            candidate("md-a", serial="SNA"),
            candidate("md-c", serial="SNC"),
        ),
        graph_generation=1,
    )
    assert [row.managed_device_id for row in prepared.scope.devices] == [
        "md-b",
        "md-a",
        "md-c",
    ]


def test_exact_id_404_is_no_change() -> None:
    from tests.intune_device_delete_fakes import FakeDevices

    api = FakeDevices(missing={"md-1"})
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1"),),
        graph_generation=1,
    )
    assert prepared.scope.devices == ()
    assert prepared.scope.already_removed[0].managed_device_id == "md-1"


def test_serial_same_allowed() -> None:
    api = FakeWrap(live_managed("md-1", serial="sn001"))
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1", serial="SN001"),),
        graph_generation=1,
    )
    assert prepared.scope.devices[0].serial_number == "sn001"


def test_serial_drift_blocked() -> None:
    api = FakeWrap(live_managed("md-1", serial="XYZ999"))
    with pytest.raises(ValueError, match="identity changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1", serial="ABC123"),),
            graph_generation=1,
        )
    assert IDENTITY_CHANGED_MESSAGE


def test_serial_missing_live_blocked() -> None:
    api = FakeWrap(live_managed("md-1", serial=None))
    with pytest.raises(ValueError, match="identity changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1"),),
            graph_generation=1,
        )


def test_retire_remains_retire_allowed() -> None:
    api = FakeWrap(live_managed("md-1"))
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1"),),
        graph_generation=1,
    )
    assert prepared.scope.devices[0].effect is IntuneDeleteEffect.RETIRE


def test_retire_to_wipe_drift_blocked() -> None:
    api = FakeWrap(live_android_wipe("md-1"))
    with pytest.raises(ValueError, match="delete effect changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1", serial="AND001"),),
            graph_generation=1,
        )
    assert EFFECT_CHANGED_MESSAGE


def test_wipe_to_retire_drift_blocked() -> None:
    api = FakeWrap(live_managed("md-wipe", serial="AND001"))
    with pytest.raises(ValueError, match="delete effect changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(wipe_candidate("md-wipe"),),
            graph_generation=1,
        )


def test_effect_unknown_blocked() -> None:
    api = FakeWrap(live_managed("md-1", os_name="Android", enrollment=None))
    with pytest.raises(ValueError, match="delete effect changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1"),),
            graph_generation=1,
        )


def test_pending_management_state_blocked() -> None:
    api = FakeWrap(live_managed("md-1", management_state="retirePending"))
    with pytest.raises(ValueError, match="eligibility changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1"),),
            graph_generation=1,
        )
    assert ELIGIBILITY_CHANGED_MESSAGE


def test_recent_sync_blocked() -> None:
    api = FakeWrap(live_managed("md-1", last_sync="2099-01-01T00:00:00Z"))
    with pytest.raises(ValueError, match="eligibility changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1"),),
            graph_generation=1,
        )


def test_invalid_last_sync_blocked() -> None:
    api = FakeWrap(live_managed("md-1", last_sync="not-a-date"))
    with pytest.raises(ValueError, match="eligibility changed"):
        build_intune_device_delete_scope(
            tenant_id=TENANT,
            devices_api=api,
            selected=(candidate("md-1"),),
            graph_generation=1,
        )


def test_autopilot_registered_is_evidence_only() -> None:
    from tests.intune_device_delete_fakes import FakeDevices

    live = live_managed("md-1")
    api = FakeDevices(
        managed={"md-1": live},
        autopilot=(live_autopilot("ap-1", serial="SN001", managed_id="md-1"),),
    )
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1"),),
        graph_generation=1,
        granted_capabilities=READ,
    )
    assert prepared.scope.devices[0].autopilot_match is AutopilotMatchEvidence.REGISTERED
    assert prepared.scope.devices[0].autopilot_id == "ap-1"


def test_autopilot_unavailable_does_not_block() -> None:
    api = FakeWrap(live_managed("md-1"))
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1"),),
        graph_generation=1,
        granted_capabilities=frozenset(),
    )
    assert prepared.scope.devices[0].autopilot_match is AutopilotMatchEvidence.UNKNOWN
    assert api.list_autopilot_calls == 0


def test_autopilot_read_failure_does_not_block() -> None:
    from tests.intune_device_delete_fakes import FakeDevices

    api = FakeDevices(
        managed={"md-1": live_managed("md-1")},
        list_autopilot_error=network_error(),
    )
    prepared = build_intune_device_delete_scope(
        tenant_id=TENANT,
        devices_api=api,
        selected=(candidate("md-1"),),
        graph_generation=1,
        granted_capabilities=READ,
    )
    assert prepared.scope.devices[0].autopilot_match is AutopilotMatchEvidence.UNKNOWN


class FakeWrap:
    def __init__(self, *devices) -> None:
        from tests.intune_device_delete_fakes import FakeDevices

        self._inner = FakeDevices(managed={device.id: device for device in devices})

    def get_managed(self, managed_device_id: str):
        return self._inner.get_managed(managed_device_id)

    def list_autopilot_devices(self):
        return self._inner.list_autopilot_devices()

    @property
    def get_calls(self):
        return self._inner.get_calls

    @property
    def list_autopilot_calls(self):
        return self._inner.list_autopilot_calls
