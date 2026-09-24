from datetime import datetime
from pathlib import Path

from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphNotFoundError
from mono365.graph.models import (
    GraphSession,
    LiveAutopilotDevice,
    LiveDirectoryDevice,
    LiveManagedDevice,
    LiveUser,
    ResolutionStatus,
)
from mono365.graph.resolver import LiveTargetResolver
from mono365.targets.models import (
    DeviceIdentityHints,
    TargetIdentity,
    TargetType,
    UserIdentityHints,
)


TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 24, 10, 0)


class FakeUsers:
    def __init__(self, responses):
        self.responses = responses
        self.calls: list[str] = []

    def get(self, identifier):
        self.calls.append(identifier)
        value = self.responses.get(identifier)
        if value is None:
            raise GraphNotFoundError(
                GraphErrorDetails(404, "NotFound", "User not found")
            )
        return value

    def find_by_mail(self, mail):
        return tuple(self.responses.get(f"mail:{mail}", ()))


class FakeDevices:
    def __init__(self):
        self.managed = {}
        self.directory = {}
        self.autopilot = {}
        self.directory_calls: list[str] = []

    def get_managed(self, identifier):
        value = self.managed.get(identifier)
        if value is None:
            raise GraphNotFoundError(GraphErrorDetails(404, "NotFound", "missing"))
        return value

    def find_directory_by_device_id(self, device_id):
        self.directory_calls.append(device_id)
        return tuple(self.directory.get(device_id, ()))

    def get_autopilot(self, identifier):
        value = self.autopilot.get(identifier)
        if value is None:
            raise GraphNotFoundError(GraphErrorDetails(404, "NotFound", "missing"))
        return value


def _session(*capabilities: GraphCapability) -> GraphSession:
    return GraphSession(
        TENANT,
        "Admin",
        "admin@example.test",
        "home",
        frozenset(capabilities),
        NOW,
    )


def _user_target(
    *,
    object_id: str | None = "A",
    upn: str | None = "john@example.test",
    enabled: bool | None = True,
) -> TargetIdentity:
    return TargetIdentity(
        TargetType.USER,
        object_id or upn or "mail@example.test",
        "John",
        upn or object_id or "mail@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
        user_hints=UserIdentityHints(
            object_id,
            upn,
            "john@example.test",
            "John",
            enabled,
            "Member",
        ),
    )


def _device_target(
    *,
    intune: str | None = "I1",
    entra: str | None = "E1",
    autopilot: str | None = "A1",
    serial: str | None = "S1",
) -> TargetIdentity:
    return TargetIdentity(
        TargetType.DEVICE,
        intune or autopilot or entra or serial or "unknown",
        "PC",
        serial or "PC",
        "Intune_ManagedDevices_Compliance",
        Path("/reports/devices.csv"),
        NOW,
        device_hints=DeviceIdentityHints(
            intune,
            entra,
            autopilot,
            serial,
            "PC",
        ),
    )


def _resolver(users, devices, session):
    return LiveTargetResolver(
        users,
        devices,
        lambda: session,
        clock=lambda: NOW,
    )


def test_user_object_id_exact_match_is_verified() -> None:
    live = LiveUser("A", "John", "john@example.test", "john@example.test", True, "Member")

    result = _resolver(
        FakeUsers({"A": live}),
        FakeDevices(),
        _session(GraphCapability.USERS_READ),
    ).resolve(_user_target())

    assert result.status is ResolutionStatus.VERIFIED
    assert result.eligible_for_future_action


def test_same_user_id_changed_upn_and_enabled_is_verified_changed() -> None:
    live = LiveUser("A", "John", "new@example.test", "john@example.test", False, "Member")

    result = _resolver(
        FakeUsers({"A": live}),
        FakeDevices(),
        _session(GraphCapability.USERS_READ),
    ).resolve(_user_target())

    assert result.status is ResolutionStatus.VERIFIED_CHANGED
    assert {check.name for check in result.checks} >= {"upn", "account_enabled"}


def test_user_not_found_by_id_or_upn() -> None:
    result = _resolver(
        FakeUsers({}),
        FakeDevices(),
        _session(GraphCapability.USERS_READ),
    ).resolve(_user_target())

    assert result.status is ResolutionStatus.NOT_FOUND


def test_user_without_object_id_resolves_by_upn() -> None:
    live = LiveUser("B", "John", "john@example.test", None, True, "Member")

    result = _resolver(
        FakeUsers({"john@example.test": live}),
        FakeDevices(),
        _session(GraphCapability.USERS_READ),
    ).resolve(_user_target(object_id=None))

    assert result.status is ResolutionStatus.VERIFIED


def test_mail_fallback_requires_unique_result() -> None:
    one = LiveUser("A", "One", None, "mail@example.test", True, "Member")
    two = LiveUser("B", "Two", None, "mail@example.test", True, "Member")
    target = _user_target(object_id=None, upn=None)

    result = _resolver(
        FakeUsers({"mail:john@example.test": (one, two)}),
        FakeDevices(),
        _session(GraphCapability.USERS_READ),
    ).resolve(target)

    assert result.status is ResolutionStatus.AMBIGUOUS


def test_deleted_user_with_recreated_upn_is_conflict() -> None:
    recreated = LiveUser("B", "John", "john@example.test", None, True, "Member")

    result = _resolver(
        FakeUsers({"john@example.test": recreated}),
        FakeDevices(),
        _session(GraphCapability.USERS_READ),
    ).resolve(_user_target(object_id="A"))

    assert result.status is ResolutionStatus.CONFLICT
    assert not result.eligible_for_future_action


def test_user_permission_missing_and_disconnected() -> None:
    target = _user_target()
    limited = _resolver(FakeUsers({}), FakeDevices(), _session()).resolve(target)
    disconnected = _resolver(FakeUsers({}), FakeDevices(), None).resolve(target)

    assert limited.status is ResolutionStatus.PERMISSION_MISSING
    assert disconnected.status is ResolutionStatus.NOT_CONNECTED


def test_all_device_services_agree_is_verified_and_uses_device_id_query() -> None:
    devices = FakeDevices()
    devices.managed["I1"] = LiveManagedDevice(
        "I1", "PC", "E1", "S1", None, "Windows", "compliant", "company", None
    )
    devices.directory["E1"] = (LiveDirectoryDevice("object-1", "E1", "PC", "Windows"),)
    devices.autopilot["A1"] = LiveAutopilotDevice("A1", "S1", None, "E1")

    result = _resolver(
        FakeUsers({}),
        devices,
        _session(
            GraphCapability.INTUNE_MANAGED_DEVICES_READ,
            GraphCapability.ENTRA_DEVICES_READ,
            GraphCapability.AUTOPILOT_DEVICES_READ,
        ),
    ).resolve(_device_target())

    assert result.status is ResolutionStatus.VERIFIED
    assert devices.directory_calls == ["E1"]
    assert result.evidence["directory_device"].id == "object-1"


def test_live_serial_or_entra_mismatch_is_conflict() -> None:
    devices = FakeDevices()
    devices.managed["I1"] = LiveManagedDevice(
        "I1", "PC", "DIFFERENT", "S2", None, None, None, None, None
    )

    result = _resolver(
        FakeUsers({}),
        devices,
        _session(GraphCapability.INTUNE_MANAGED_DEVICES_READ),
    ).resolve(_device_target(autopilot=None))

    assert result.status is ResolutionStatus.CONFLICT


def test_ambiguous_directory_result() -> None:
    devices = FakeDevices()
    devices.directory["E1"] = (
        LiveDirectoryDevice("one", "E1", None, None),
        LiveDirectoryDevice("two", "E1", None, None),
    )

    result = _resolver(
        FakeUsers({}),
        devices,
        _session(GraphCapability.ENTRA_DEVICES_READ),
    ).resolve(_device_target(intune=None, autopilot=None))

    assert result.status is ResolutionStatus.AMBIGUOUS


def test_serial_only_is_insufficient_identity() -> None:
    result = _resolver(
        FakeUsers({}),
        FakeDevices(),
        _session(GraphCapability.ENTRA_DEVICES_READ),
    ).resolve(_device_target(intune=None, entra=None, autopilot=None))

    assert result.status is ResolutionStatus.INSUFFICIENT_IDENTITY


def test_missing_intune_permission_allows_partial_entra_validation() -> None:
    devices = FakeDevices()
    devices.directory["E1"] = (LiveDirectoryDevice("object-1", "E1", None, None),)

    result = _resolver(
        FakeUsers({}),
        devices,
        _session(GraphCapability.ENTRA_DEVICES_READ),
    ).resolve(_device_target(autopilot=None))

    assert result.status is ResolutionStatus.PARTIALLY_VERIFIED
    assert (
        GraphCapability.INTUNE_MANAGED_DEVICES_READ
        in result.missing_capabilities
    )
