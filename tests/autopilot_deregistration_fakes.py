"""Shared fakes for Autopilot deregistration tests."""

from __future__ import annotations

from mono365.actions.autopilot_cleanup import AutopilotCleanupCandidate, AutopilotCleanupEligibility
from mono365.actions.autopilot_deregistration import (
    AutopilotDeregistrationDevice,
    AutopilotIntuneCorrelation,
)
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphNotFoundError
from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice
from mono365.graph.mutation import GraphMutationResult


def not_found() -> GraphNotFoundError:
    return GraphNotFoundError(
        GraphErrorDetails(status=404, code="NotFound", message="missing")
    )


def network_error() -> GraphNetworkError:
    return GraphNetworkError(
        GraphErrorDetails(status=None, code="network_error", message="timeout")
    )


def live_autopilot(
    autopilot_id: str = "ap-1",
    *,
    serial: str | None = "SN001",
    upn: str | None = None,
    addressable: str | None = None,
    managed_id: str | None = None,
    entra_id: str | None = None,
    model: str | None = "Latitude",
) -> LiveAutopilotDevice:
    return LiveAutopilotDevice(
        id=autopilot_id,
        serial_number=serial,
        group_tag=None,
        azure_ad_device_id=entra_id,
        managed_device_id=managed_id,
        user_principal_name=upn,
        addressable_user_name=addressable,
        model=model,
        manufacturer="Dell",
    )


def live_managed(
    managed_id: str = "md-1",
    *,
    serial: str | None = "SN-INTUNE",
    entra_id: str | None = "entra-1",
) -> LiveManagedDevice:
    return LiveManagedDevice(
        id=managed_id,
        device_name="LAPTOP",
        azure_ad_device_id=entra_id,
        serial_number=serial,
        user_principal_name=None,
        operating_system="Windows",
        compliance_state=None,
        owner_type=None,
        last_sync=None,
    )


def candidate(
    autopilot_id: str = "ap-1",
    *,
    serial: str | None = "SN001",
    eligibility: AutopilotCleanupEligibility = AutopilotCleanupEligibility.ELIGIBLE,
) -> AutopilotCleanupCandidate:
    return AutopilotCleanupCandidate(
        autopilot_id=autopilot_id,
        serial_number=serial,
        manufacturer="Dell",
        model="Latitude",
        group_tag=None,
        user_principal_name=None,
        enrollment_state=None,
        last_contacted_date_time=None,
        managed_device_id=None,
        eligibility=eligibility,
        warnings=(),
    )


def frozen_device(
    autopilot_id: str = "ap-1",
    *,
    serial: str = "SN001",
    upn: str | None = None,
    requires_unassign: bool | None = None,
) -> AutopilotDeregistrationDevice:
    assigned = upn
    return AutopilotDeregistrationDevice(
        autopilot_id=autopilot_id,
        serial_number=serial,
        manufacturer="Dell",
        model="Latitude",
        group_tag=None,
        enrollment_state=None,
        last_contacted_date_time=None,
        current_user_principal_name=assigned,
        current_addressable_user_name=None,
        azure_ad_device_id=None,
        original_managed_device_id=None,
        correlation=AutopilotIntuneCorrelation.ABSENT,
        correlation_method=None,
        requires_user_unassignment=(
            requires_unassign if requires_unassign is not None else assigned is not None
        ),
    )


class FakeDevices:
    def __init__(
        self,
        *,
        autopilot: dict[str, LiveAutopilotDevice] | None = None,
        missing: set[str] | None = None,
        managed: tuple[LiveManagedDevice, ...] = (),
        incomplete: bool = False,
        get_error=None,
        list_error=None,
    ) -> None:
        self.autopilot = dict(autopilot or {})
        self.missing = set(missing or ())
        self.managed = managed
        self.incomplete = incomplete
        self.get_error = get_error
        self.list_error = list_error
        self.get_calls: list[str] = []
        self.list_calls = 0

    def get_autopilot(self, autopilot_id: str) -> LiveAutopilotDevice:
        self.get_calls.append(autopilot_id)
        if self.get_error is not None:
            raise self.get_error
        if autopilot_id in self.missing:
            raise not_found()
        if autopilot_id not in self.autopilot:
            raise not_found()
        return self.autopilot[autopilot_id]

    def list_managed_devices(self) -> tuple[LiveManagedDevice, ...]:
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        if self.incomplete:
            from mono365.graph.devices import IncompleteManagedQuery

            raise IncompleteManagedQuery()
        return self.managed


class FakeMutation:
    def __init__(
        self,
        *,
        unassign=None,
        delete=None,
        unassign_error=None,
        delete_error=None,
    ) -> None:
        self.unassign_result = unassign or GraphMutationResult(
            success=True, status=204, request_id="unassign-1", payload=None
        )
        self.delete_result = delete or GraphMutationResult(
            success=True, status=204, request_id="delete-1", payload=None
        )
        self.unassign_error = unassign_error
        self.delete_error = delete_error
        self.unassign_calls: list[str] = []
        self.delete_calls: list[str] = []

    def unassign_autopilot_user(self, autopilot_id: str):
        self.unassign_calls.append(autopilot_id)
        if self.unassign_error is not None:
            raise self.unassign_error
        return self.unassign_result

    def delete_autopilot_device(self, autopilot_id: str):
        self.delete_calls.append(autopilot_id)
        if self.delete_error is not None:
            raise self.delete_error
        return self.delete_result
