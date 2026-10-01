"""Shared fakes for Intune managed-device delete tests."""

from __future__ import annotations

from mono365.actions.intune_cleanup import (
    AutopilotMatchEvidence,
    IntuneCleanupCandidate,
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
)
from mono365.actions.intune_device_delete import IntuneDeviceDeleteTarget
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphNotFoundError
from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice
from mono365.graph.mutation import GraphMutationResult

STALE_SYNC = "2020-01-01T00:00:00Z"
TENANT = "tenant-1"


def not_found() -> GraphNotFoundError:
    return GraphNotFoundError(
        GraphErrorDetails(status=404, code="NotFound", message="missing")
    )


def network_error() -> GraphNetworkError:
    return GraphNetworkError(
        GraphErrorDetails(status=None, code="network_error", message="timeout")
    )


def live_managed(
    managed_id: str = "md-1",
    *,
    serial: str | None = "SN001",
    name: str | None = "LAPTOP",
    os_name: str | None = "Windows",
    os_version: str | None = "11",
    enrollment: str | None = "windowsAzureADJoin",
    last_sync: str | None = STALE_SYNC,
    management_state: str | None = "managed",
    upn: str | None = "alex@contoso.com",
    entra_id: str | None = "entra-1",
    owner_type: str | None = "company",
) -> LiveManagedDevice:
    return LiveManagedDevice(
        id=managed_id,
        device_name=name,
        azure_ad_device_id=entra_id,
        serial_number=serial,
        user_principal_name=upn,
        operating_system=os_name,
        os_version=os_version,
        compliance_state="compliant",
        owner_type=owner_type,
        last_sync=last_sync,
        management_state=management_state,
        device_enrollment_type=enrollment,
    )


def live_android_wipe(managed_id: str = "md-wipe") -> LiveManagedDevice:
    return live_managed(
        managed_id,
        serial="AND001",
        name="PIXEL",
        os_name="Android",
        os_version="14",
        enrollment="androidEnterpriseFullyManaged",
    )


def live_autopilot(
    autopilot_id: str = "ap-1",
    *,
    serial: str | None = "SN001",
    managed_id: str | None = "md-1",
    entra_id: str | None = "entra-1",
) -> LiveAutopilotDevice:
    return LiveAutopilotDevice(
        id=autopilot_id,
        serial_number=serial,
        group_tag=None,
        azure_ad_device_id=entra_id,
        managed_device_id=managed_id,
    )


def candidate(
    managed_id: str = "md-1",
    *,
    serial: str | None = "SN001",
    effect: IntuneDeleteEffect = IntuneDeleteEffect.RETIRE,
    eligibility: IntuneCleanupEligibility = IntuneCleanupEligibility.ELIGIBLE,
    os_name: str | None = "Windows",
    enrollment: str | None = "windowsAzureADJoin",
    name: str | None = "LAPTOP",
) -> IntuneCleanupCandidate:
    return IntuneCleanupCandidate(
        managed_device_id=managed_id,
        device_name=name,
        serial_number=serial,
        user_principal_name="alex@contoso.com",
        operating_system=os_name,
        owner_type="company",
        enrollment_type=enrollment,
        last_sync=STALE_SYNC,
        management_state="managed",
        azure_ad_device_id="entra-1",
        autopilot_id=None,
        autopilot_inventory_complete=True,
        effect=effect,
        eligibility=eligibility,
        warnings=(),
        autopilot_match=AutopilotMatchEvidence.NONE,
    )


def wipe_candidate(managed_id: str = "md-wipe") -> IntuneCleanupCandidate:
    return candidate(
        managed_id,
        serial="AND001",
        effect=IntuneDeleteEffect.WIPE,
        os_name="Android",
        enrollment="androidEnterpriseFullyManaged",
        name="PIXEL",
    )


def frozen_device(
    managed_id: str = "md-1",
    *,
    serial: str = "SN001",
    effect: IntuneDeleteEffect = IntuneDeleteEffect.RETIRE,
    os_name: str | None = "Windows",
    enrollment: str | None = "windowsAzureADJoin",
    name: str | None = "LAPTOP",
    last_sync: str | None = STALE_SYNC,
    management_state: str | None = "managed",
    autopilot_match: AutopilotMatchEvidence = AutopilotMatchEvidence.NONE,
    autopilot_id: str | None = None,
) -> IntuneDeviceDeleteTarget:
    return IntuneDeviceDeleteTarget(
        managed_device_id=managed_id,
        device_name=name,
        serial_number=serial,
        user_principal_name="alex@contoso.com",
        operating_system=os_name,
        os_version="11",
        owner_type="company",
        enrollment_type=enrollment,
        management_state=management_state,
        management_agent=None,
        last_sync=last_sync,
        enrolled_date_time=None,
        azure_ad_device_id="entra-1",
        effect=effect,
        autopilot_match=autopilot_match,
        autopilot_id=autopilot_id,
    )


def frozen_wipe(managed_id: str = "md-wipe") -> IntuneDeviceDeleteTarget:
    return frozen_device(
        managed_id,
        serial="AND001",
        effect=IntuneDeleteEffect.WIPE,
        os_name="Android",
        enrollment="androidEnterpriseFullyManaged",
        name="PIXEL",
    )


class FakeDevices:
    def __init__(
        self,
        *,
        managed: dict[str, LiveManagedDevice] | None = None,
        missing: set[str] | None = None,
        autopilot: tuple[LiveAutopilotDevice, ...] = (),
        get_error=None,
        list_autopilot_error=None,
        incomplete_autopilot: bool = False,
    ) -> None:
        self.managed = dict(managed or {})
        self.missing = set(missing or ())
        self.autopilot = autopilot
        self.get_error = get_error
        self.list_autopilot_error = list_autopilot_error
        self.incomplete_autopilot = incomplete_autopilot
        self.get_calls: list[str] = []
        self.list_autopilot_calls = 0

    def get_managed(self, managed_device_id: str) -> LiveManagedDevice:
        self.get_calls.append(managed_device_id)
        if self.get_error is not None:
            raise self.get_error
        if managed_device_id in self.missing:
            raise not_found()
        if managed_device_id not in self.managed:
            raise not_found()
        return self.managed[managed_device_id]

    def list_autopilot_devices(self) -> tuple[LiveAutopilotDevice, ...]:
        self.list_autopilot_calls += 1
        if self.list_autopilot_error is not None:
            raise self.list_autopilot_error
        if self.incomplete_autopilot:
            from mono365.graph.devices import IncompleteAutopilotQuery

            raise IncompleteAutopilotQuery()
        return self.autopilot


class FakeMutation:
    def __init__(
        self,
        *,
        delete=None,
        delete_error=None,
        errors: dict[str, Exception] | None = None,
        auto_remove: FakeDevices | None = None,
    ) -> None:
        self.delete_result = delete or GraphMutationResult(
            success=True, status=204, request_id="delete-1", payload=None
        )
        self.delete_error = delete_error
        self.errors = dict(errors or {})
        self.auto_remove = auto_remove
        self.delete_calls: list[str] = []

    def delete_managed_device(self, managed_device_id: str):
        self.delete_calls.append(managed_device_id)
        if managed_device_id in self.errors:
            raise self.errors[managed_device_id]
        if self.delete_error is not None:
            raise self.delete_error
        if self.auto_remove is not None:
            self.auto_remove.missing.add(managed_device_id)
            self.auto_remove.managed.pop(managed_device_id, None)
        return self.delete_result
