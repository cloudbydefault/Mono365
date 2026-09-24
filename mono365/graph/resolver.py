"""Live target resolution against read-only Microsoft Graph evidence."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from types import MappingProxyType

from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import GraphDevices
from mono365.graph.errors import (
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import (
    GraphSession,
    LiveAutopilotDevice,
    LiveDirectoryDevice,
    LiveManagedDevice,
    LiveTargetResolution,
    LiveUser,
    ResolutionCheck,
    ResolutionStatus,
)
from mono365.graph.users import GraphUsers
from mono365.targets.models import TargetIdentity, TargetType


class LiveTargetResolver:
    """Resolve one snapshot target using service-specific identifiers."""

    def __init__(
        self,
        users: GraphUsers,
        devices: GraphDevices,
        session_provider: Callable[[], GraphSession | None],
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._devices = devices
        self._session_provider = session_provider
        self._clock = clock or datetime.now

    def resolve(self, target: TargetIdentity) -> LiveTargetResolution:
        session = self._session_provider()
        if session is None:
            return self._result(target, ResolutionStatus.NOT_CONNECTED)
        try:
            if target.target_type is TargetType.USER:
                return self._resolve_user(target, session)
            return self._resolve_device(target, session)
        except GraphNotConnectedError as error:
            return self._result(
                target,
                ResolutionStatus.NOT_CONNECTED,
                session=session,
                safe_error=str(error),
            )
        except GraphPermissionError as error:
            return self._result(
                target,
                ResolutionStatus.PERMISSION_MISSING,
                session=session,
                safe_error=error.details.message,
            )
        except GraphRequestError as error:
            return self._result(
                target,
                ResolutionStatus.ERROR,
                session=session,
                safe_error=error.details.message,
            )
        except (ValueError, TypeError) as error:
            return self._result(
                target,
                ResolutionStatus.ERROR,
                session=session,
                safe_error=str(error),
            )

    def _resolve_user(
        self,
        target: TargetIdentity,
        session: GraphSession,
    ) -> LiveTargetResolution:
        required = frozenset({GraphCapability.USERS_READ})
        if not session.has(GraphCapability.USERS_READ):
            return self._missing(target, session, required)
        hints = target.user_hints
        if hints is None:
            return self._result(
                target,
                ResolutionStatus.INSUFFICIENT_IDENTITY,
                session=session,
                required=required,
            )

        live: LiveUser | None = None
        object_id_missing = False
        if hints.object_id:
            try:
                live = self._users.get(hints.object_id)
            except GraphNotFoundError:
                object_id_missing = True
        if live is None and hints.upn:
            try:
                upn_user = self._users.get(hints.upn)
            except GraphNotFoundError:
                upn_user = None
            if upn_user is not None:
                if object_id_missing and hints.object_id and not _equal(
                    upn_user.id,
                    hints.object_id,
                ):
                    return self._result(
                        target,
                        ResolutionStatus.CONFLICT,
                        session=session,
                        required=required,
                        checks=(
                            ResolutionCheck(
                                "user_object_id",
                                False,
                                "Snapshot user ID no longer resolves, but the UPN belongs to another object.",
                                "users",
                            ),
                        ),
                        evidence={"user": upn_user},
                    )
                live = upn_user
        if live is None and hints.mail:
            matches = self._users.find_by_mail(hints.mail)
            if len(matches) > 1:
                return self._result(
                    target,
                    ResolutionStatus.AMBIGUOUS,
                    session=session,
                    required=required,
                )
            if len(matches) == 1:
                live = matches[0]
        if live is None:
            return self._result(
                target,
                ResolutionStatus.NOT_FOUND,
                session=session,
                required=required,
            )

        checks: list[ResolutionCheck] = []
        if hints.object_id:
            id_matches = _equal(hints.object_id, live.id)
            checks.append(
                ResolutionCheck(
                    "user_object_id",
                    id_matches,
                    "Snapshot object ID matches live user."
                    if id_matches
                    else "Live user object ID conflicts with snapshot.",
                    "users",
                )
            )
            if not id_matches:
                return self._result(
                    target,
                    ResolutionStatus.CONFLICT,
                    session=session,
                    required=required,
                    checks=tuple(checks),
                    evidence={"user": live},
                )

        drift = _user_drift(hints, live)
        checks.extend(drift)
        return self._result(
            target,
            ResolutionStatus.VERIFIED_CHANGED if drift else ResolutionStatus.VERIFIED,
            session=session,
            required=required,
            checks=tuple(checks),
            evidence={"user": live},
        )

    def _resolve_device(
        self,
        target: TargetIdentity,
        session: GraphSession,
    ) -> LiveTargetResolution:
        hints = target.device_hints
        if hints is None or not any(
            (
                hints.intune_device_id,
                hints.entra_device_id,
                hints.autopilot_object_id,
            )
        ):
            return self._result(
                target,
                ResolutionStatus.INSUFFICIENT_IDENTITY,
                session=session,
            )

        evidence: dict[str, object] = {}
        checks: list[ResolutionCheck] = []
        required: set[GraphCapability] = set()
        missing: set[GraphCapability] = set()
        not_found = 0
        attempted = 0

        if hints.intune_device_id:
            capability = GraphCapability.INTUNE_MANAGED_DEVICES_READ
            required.add(capability)
            if not session.has(capability):
                missing.add(capability)
                checks.append(
                    ResolutionCheck(
                        "intune_permission",
                        None,
                        "Permission missing: Intune managed device read.",
                        "managed_devices",
                    )
                )
            else:
                attempted += 1
                try:
                    managed = self._devices.get_managed(hints.intune_device_id)
                    evidence["managed_device"] = managed
                    checks.extend(_managed_checks(hints, managed))
                except GraphNotFoundError:
                    not_found += 1
                    checks.append(
                        ResolutionCheck(
                            "managed_device_found",
                            None,
                            "Intune managed device no longer exists.",
                            "managed_devices",
                        )
                    )
        if hints.entra_device_id:
            capability = GraphCapability.ENTRA_DEVICES_READ
            required.add(capability)
            if not session.has(capability):
                missing.add(capability)
                checks.append(
                    ResolutionCheck(
                        "directory_permission",
                        None,
                        "Permission missing: Entra directory device read.",
                        "directory_devices",
                    )
                )
            else:
                attempted += 1
                directory = self._devices.find_directory_by_device_id(
                    hints.entra_device_id
                )
                if len(directory) > 1:
                    return self._result(
                        target,
                        ResolutionStatus.AMBIGUOUS,
                        session=session,
                        required=frozenset(required),
                        evidence={"directory_devices": directory},
                    )
                if not directory:
                    not_found += 1
                    checks.append(
                        ResolutionCheck(
                            "directory_device_found",
                            None,
                            "No directory device has the snapshot deviceId.",
                            "directory_devices",
                        )
                    )
                else:
                    evidence["directory_device"] = directory[0]
                    checks.append(
                        ResolutionCheck(
                            "entra_device_id",
                            _equal(hints.entra_device_id, directory[0].device_id),
                            "Directory deviceId matches snapshot Entra device ID.",
                            "directory_devices",
                        )
                    )
        if hints.autopilot_object_id:
            capability = GraphCapability.AUTOPILOT_DEVICES_READ
            required.add(capability)
            if not session.has(capability):
                missing.add(capability)
                checks.append(
                    ResolutionCheck(
                        "autopilot_permission",
                        None,
                        "Permission missing: Autopilot device read.",
                        "autopilot",
                    )
                )
            else:
                attempted += 1
                try:
                    autopilot = self._devices.get_autopilot(
                        hints.autopilot_object_id
                    )
                    evidence["autopilot_device"] = autopilot
                    checks.extend(_autopilot_checks(hints, autopilot))
                except GraphNotFoundError:
                    not_found += 1
                    checks.append(
                        ResolutionCheck(
                            "autopilot_device_found",
                            None,
                            "Autopilot identity no longer exists.",
                            "autopilot",
                        )
                    )

        checks.extend(_cross_service_checks(evidence))
        if any(check.passed is False for check in checks):
            status = ResolutionStatus.CONFLICT
        elif evidence and (missing or not_found):
            status = ResolutionStatus.PARTIALLY_VERIFIED
        elif evidence:
            status = ResolutionStatus.VERIFIED
        elif missing and attempted == 0:
            status = ResolutionStatus.PERMISSION_MISSING
        elif attempted and not_found == attempted:
            status = ResolutionStatus.NOT_FOUND
        else:
            status = ResolutionStatus.ERROR
        return self._result(
            target,
            status,
            session=session,
            required=frozenset(required),
            missing=frozenset(missing),
            checks=tuple(checks),
            evidence=evidence,
        )

    def _missing(
        self,
        target: TargetIdentity,
        session: GraphSession,
        required: frozenset[GraphCapability],
    ) -> LiveTargetResolution:
        return self._result(
            target,
            ResolutionStatus.PERMISSION_MISSING,
            session=session,
            required=required,
            missing=required - session.granted_capabilities,
        )

    def _result(
        self,
        target: TargetIdentity,
        status: ResolutionStatus,
        *,
        session: GraphSession | None = None,
        required: frozenset[GraphCapability] = frozenset(),
        missing: frozenset[GraphCapability] = frozenset(),
        checks: tuple[ResolutionCheck, ...] = (),
        evidence: dict[str, object] | None = None,
        safe_error: str | None = None,
    ) -> LiveTargetResolution:
        return LiveTargetResolution(
            target=target,
            status=status,
            tenant_id=session.tenant_id if session else None,
            resolved_at=self._clock(),
            checks=checks,
            evidence=MappingProxyType(dict(evidence or {})),
            safe_error=safe_error,
            required_capabilities=required,
            missing_capabilities=missing,
        )


def _user_drift(hints: object, live: LiveUser) -> list[ResolutionCheck]:
    from mono365.targets.models import UserIdentityHints

    assert isinstance(hints, UserIdentityHints)
    checks: list[ResolutionCheck] = []
    for name, snapshot, current in (
        ("UPN", hints.upn, live.user_principal_name),
        ("mail", hints.mail, live.mail),
        ("display name", hints.display_name, live.display_name),
        ("account enabled", hints.account_enabled, live.account_enabled),
        ("user type", hints.user_type, live.user_type),
    ):
        if snapshot is not None and current is not None and not _equal(snapshot, current):
            checks.append(
                ResolutionCheck(
                    name.casefold().replace(" ", "_"),
                    None,
                    f"{name} changed from snapshot value.",
                    "users",
                )
            )
    return checks


def _managed_checks(hints: object, live: LiveManagedDevice) -> list[ResolutionCheck]:
    from mono365.targets.models import DeviceIdentityHints

    assert isinstance(hints, DeviceIdentityHints)
    return _identity_checks(
        (
            ("managed_device_id", hints.intune_device_id, live.id),
            ("entra_device_id", hints.entra_device_id, live.azure_ad_device_id),
            ("serial_number", hints.serial_number, live.serial_number),
        ),
        "managed_devices",
    )


def _autopilot_checks(
    hints: object,
    live: LiveAutopilotDevice,
) -> list[ResolutionCheck]:
    from mono365.targets.models import DeviceIdentityHints

    assert isinstance(hints, DeviceIdentityHints)
    return _identity_checks(
        (
            ("autopilot_object_id", hints.autopilot_object_id, live.id),
            ("entra_device_id", hints.entra_device_id, live.azure_ad_device_id),
            ("serial_number", hints.serial_number, live.serial_number),
        ),
        "autopilot",
    )


def _identity_checks(
    values: tuple[tuple[str, str | None, str | None], ...],
    source: str,
) -> list[ResolutionCheck]:
    return [
        ResolutionCheck(
            name,
            _equal(snapshot, current),
            f"{name.replace('_', ' ').title()} "
            + ("matches." if _equal(snapshot, current) else "conflicts."),
            source,
        )
        for name, snapshot, current in values
        if snapshot is not None and current is not None
    ]


def _cross_service_checks(evidence: dict[str, object]) -> list[ResolutionCheck]:
    managed = evidence.get("managed_device")
    directory = evidence.get("directory_device")
    autopilot = evidence.get("autopilot_device")
    checks: list[ResolutionCheck] = []
    if isinstance(managed, LiveManagedDevice) and isinstance(
        directory, LiveDirectoryDevice
    ):
        checks.extend(
            _identity_checks(
                (
                    (
                        "managed_directory_device_id",
                        managed.azure_ad_device_id,
                        directory.device_id,
                    ),
                ),
                "cross_service",
            )
        )
    if isinstance(managed, LiveManagedDevice) and isinstance(
        autopilot, LiveAutopilotDevice
    ):
        checks.extend(
            _identity_checks(
                (
                    ("managed_autopilot_serial", managed.serial_number, autopilot.serial_number),
                ),
                "cross_service",
            )
        )
    return checks


def _equal(left: object, right: object) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        return left.strip().casefold() == right.strip().casefold()
    return left == right
