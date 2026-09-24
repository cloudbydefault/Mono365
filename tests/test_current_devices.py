from datetime import datetime
from pathlib import Path

from mono365.current_data.devices import CurrentDeviceRepository
from mono365.reports.models import ReportSnapshot
from mono365.reports.table import CurrentReportRow, CurrentReportTable


def _table(
    family: str,
    rows: list[dict[str, str]],
) -> CurrentReportTable:
    snapshot = ReportSnapshot(
        Path(f"/reports/{family}_20260923-100000.csv"),
        family,
        datetime(2026, 9, 23, 10, 0),
    )
    return CurrentReportTable(
        snapshot,
        tuple(rows[0]) if rows else (),
        tuple(
            CurrentReportRow.from_values(index + 2, row)
            for index, row in enumerate(rows)
        ),
        "utf-8",
        ",",
    )


def test_device_serial_id_and_name_search() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "DeviceName": "OPS-LAPTOP-01",
                        "SerialNumber": "ABC123",
                        "ManagedDeviceId": "INTUNE-1",
                        "AzureADDeviceId": "ENTRA-1",
                        "OperatingSystem": "Windows",
                    }
                ],
            ),
        )
    )

    assert repository.by_identifier("abc123").device_name == "OPS-LAPTOP-01"
    assert repository.by_identifier("intune-1").serial_number == "ABC123"
    assert repository.search("laptop")[0].entra_device_id == "ENTRA-1"


def test_platform_distinction_across_current_families() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_iOS_Devices",
                [{"DeviceName": "Phone", "SerialNumber": "IOS1", "Platform": "iOS"}],
            ),
            _table(
                "Intune_Android_Devices",
                [
                    {
                        "DeviceName": "Scanner",
                        "SerialNumber": "AND1",
                        "Platform": "Android",
                    }
                ],
            ),
        )
    )

    assert repository.by_identifier("ios1").platform == "iOS"
    assert repository.by_identifier("and1").platform == "Android"
    assert {device.platform for device in repository.devices} == {"iOS", "Android"}


def test_cross_family_records_merge_only_on_shared_identifier() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "DeviceName": "PC-01",
                        "SerialNumber": "SERIAL-1",
                        "ManagedDeviceId": "INTUNE-1",
                        "ComplianceState": "compliant",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [
                    {
                        "SerialNumber": "SERIAL-1",
                        "AutopilotObjectId": "AUTO-1",
                    }
                ],
            ),
        )
    )

    assert len(repository.devices) == 1
    device = repository.devices[0]
    assert device.intune_device_id == "INTUNE-1"
    assert device.autopilot_object_id == "AUTO-1"
    assert device.compliance == "compliant"


def test_legacy_report_family_and_managed_email_are_supported() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_iOS_Devices_Report",
                [
                    {
                        "DeviceName": "Legacy iPhone",
                        "IntuneDeviceId": "IOS-1",
                        "EmailAddress": "owner@example.com",
                        "OperatingSystem": "iOS",
                    }
                ],
            ),
        )
    )

    device = repository.by_identifier("ios-1")
    assert device is not None
    assert device.associated_upn == "owner@example.com"
    assert device.provenance.family == "Intune_iOS_Devices_Report"


def test_same_serial_without_conflicting_identifiers_merges() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "SerialNumber": "S1",
                        "ManagedDeviceId": "I1",
                        "DeviceName": "Managed PC",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [{"SerialNumber": "S1", "AutopilotObjectId": "A1"}],
            ),
        )
    )

    assert len(repository.devices) == 1
    assert repository.devices[0].intune_device_id == "I1"
    assert repository.devices[0].autopilot_object_id == "A1"


def test_same_serial_different_entra_ids_do_not_merge() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "SerialNumber": "ABC123",
                        "AzureADDeviceId": "ENTRA-1",
                        "ManagedDeviceId": "INTUNE-1",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [
                    {
                        "SerialNumber": "ABC123",
                        "AzureADDeviceId": "ENTRA-2",
                        "AutopilotObjectId": "AUTO-2",
                    }
                ],
            ),
        )
    )

    assert len(repository.devices) == 2
    entra_ids = {device.entra_device_id for device in repository.devices}
    assert entra_ids == {"ENTRA-1", "ENTRA-2"}


def test_same_serial_different_intune_ids_do_not_merge() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [{"SerialNumber": "S1", "ManagedDeviceId": "I1"}],
            ),
            _table(
                "Intune_iOS_Devices",
                [{"SerialNumber": "S1", "IntuneDeviceId": "I2", "DeviceName": "Other"}],
            ),
        )
    )

    assert len(repository.devices) == 2


def test_same_entra_different_serials_do_not_merge() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "AzureADDeviceId": "E1",
                        "SerialNumber": "S1",
                        "DeviceName": "A",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [
                    {
                        "AzureADDeviceId": "E1",
                        "SerialNumber": "S2",
                        "DisplayName": "B",
                    }
                ],
            ),
        )
    )

    assert len(repository.devices) == 2


def test_matching_entra_and_serial_merge() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "AzureADDeviceId": "E1",
                        "SerialNumber": "S1",
                        "ComplianceState": "compliant",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [
                    {
                        "AzureADDeviceId": "E1",
                        "SerialNumber": "S1",
                        "AutopilotObjectId": "AUTO-1",
                    }
                ],
            ),
        )
    )

    assert len(repository.devices) == 1
    device = repository.devices[0]
    assert device.compliance == "compliant"
    assert device.autopilot_object_id == "AUTO-1"


def test_conflict_rejected_records_remain_searchable() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "SerialNumber": "ABC123",
                        "AzureADDeviceId": "ENTRA-1",
                        "DeviceName": "Managed-One",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [
                    {
                        "SerialNumber": "ABC123",
                        "AzureADDeviceId": "ENTRA-2",
                        "DisplayName": "Autopilot-Two",
                    }
                ],
            ),
        )
    )

    names = {device.device_name for device in repository.search("ABC123")}
    assert names == {"Managed-One", "Autopilot-Two"}


def test_ambiguous_shared_serial_lookup_returns_none() -> None:
    repository = CurrentDeviceRepository(
        (
            _table(
                "Intune_ManagedDevices_Compliance",
                [
                    {
                        "SerialNumber": "SHARED",
                        "AzureADDeviceId": "ENTRA-1",
                    }
                ],
            ),
            _table(
                "Intune_Devices_Autopilot",
                [
                    {
                        "SerialNumber": "SHARED",
                        "AzureADDeviceId": "ENTRA-2",
                    }
                ],
            ),
        )
    )

    assert repository.by_identifier("shared") is None
    assert "shared" in repository.duplicate_identifiers
