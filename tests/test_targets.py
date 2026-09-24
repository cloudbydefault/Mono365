from datetime import datetime
from pathlib import Path
from types import MappingProxyType

from mono365.current_data.models import DeviceSummary, SnapshotProvenance, UserSummary
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore


PROVENANCE = SnapshotProvenance(
    "Entra_Users_Properties",
    Path("/reports/users.csv"),
    datetime(2026, 9, 23, 10, 0),
    2,
)


def _user(identifier: str, upn: str) -> UserSummary:
    return UserSummary(
        object_id=identifier,
        display_name=upn.split("@")[0].title(),
        upn=upn,
        mail=None,
        account_enabled=True,
        user_type="Member",
        department=None,
        job_title=None,
        manager=None,
        created_at=None,
        last_activity=None,
        provenance=PROVENANCE,
        raw_values=MappingProxyType({}),
    )


def _device(identifier: str) -> DeviceSummary:
    return DeviceSummary(
        device_name="PC-01",
        serial_number=identifier,
        intune_device_id=None,
        entra_device_id=None,
        autopilot_object_id=None,
        associated_upn=None,
        platform="Windows",
        operating_system=None,
        compliance=None,
        ownership=None,
        last_sync=None,
        provenance=SnapshotProvenance(
            "Intune_Devices_Autopilot",
            Path("/reports/devices.csv"),
            datetime(2026, 9, 23, 10, 0),
            2,
        ),
        raw_values=MappingProxyType({}),
    )


def test_selection_add_remove_deduplicate_order_and_clear() -> None:
    store = TargetSelectionStore()
    first = TargetIdentity.from_user(_user("1", "a@example.com"))
    second = TargetIdentity.from_user(_user("2", "b@example.com"))

    assert store.add(first)
    assert not store.add(first)
    assert store.add(second)
    assert store.snapshot() == (first, second)
    assert store.remove(first)
    assert store.snapshot() == (second,)
    store.clear()
    assert store.snapshot() == ()


def test_selection_allows_mixed_target_types_and_notifies_consumers() -> None:
    store = TargetSelectionStore()
    snapshots: list[tuple[TargetIdentity, ...]] = []
    store.subscribe(snapshots.append)
    user = TargetIdentity.from_user(_user("1", "a@example.com"))
    device = TargetIdentity.from_device(_device("SERIAL-1"))

    store.add_many((user, device))

    assert store.count == 2
    assert snapshots[-1] == (user, device)
    assert user.source_snapshot == Path("/reports/users.csv")
    assert device.source_family == "Intune_Devices_Autopilot"


def test_selection_store_survives_multiple_consumers() -> None:
    store = TargetSelectionStore()
    first_consumer: list[int] = []
    second_consumer: list[int] = []
    store.subscribe(lambda targets: first_consumer.append(len(targets)))
    store.subscribe(lambda targets: second_consumer.append(len(targets)))

    store.add(TargetIdentity.from_user(_user("1", "a@example.com")))

    assert first_consumer[-1] == 1
    assert second_consumer[-1] == 1


def test_user_and_device_targets_preserve_typed_identity_hints() -> None:
    user = TargetIdentity.from_user(_user("USER-1", "a@example.com"))
    device = TargetIdentity.from_device(_device("SERIAL-1"))

    assert user.user_hints.object_id == "USER-1"
    assert user.user_hints.upn == "a@example.com"
    assert device.device_hints.serial_number == "SERIAL-1"
    assert device.user_hints is None
