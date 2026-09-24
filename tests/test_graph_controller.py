import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.graph.models import (
    GraphConfiguration,
    GraphConnection,
    GraphConnectionState,
    GraphSession,
    LiveTargetResolution,
    ResolutionStatus,
)
from mono365.graph.store import LiveResolutionStore
from mono365.targets.models import TargetIdentity, TargetType
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.graph_state import GraphStateController


TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "33333333-3333-4333-8333-333333333333"
CLIENT_A = "22222222-2222-4222-8222-222222222222"
CLIENT_B = "44444444-4444-4444-8444-444444444444"
NOW = datetime(2026, 9, 24, 10, 0)


class BackgroundPool:
    def start(self, runnable):
        threading.Thread(target=runnable.run, daemon=True).start()


class BlockingResolver:
    def __init__(self, gates_and_results):
        self._steps = list(gates_and_results)
        self._index = 0
        self._lock = threading.Lock()
        self.started = [threading.Event() for _ in gates_and_results]

    def resolve(self, target):
        with self._lock:
            index = self._index
            self._index += 1
            gate, result = self._steps[index]
        self.started[index].set()
        gate.wait(timeout=5)
        return result


class ControllerService:
    def __init__(self, resolver=None):
        self.resolver = resolver
        self.resolutions = LiveResolutionStore()
        self.generation = 0
        self.configuration = None
        self.connection = GraphConnection(GraphConnectionState.DISCONNECTED)
        self.connect_gate = threading.Event()
        self.connect_result = GraphConnection(GraphConnectionState.CONNECTED, TENANT_A)
        self.connect_started = threading.Event()

    def invalidate(self):
        self.generation += 1
        return self.generation

    def configure(self, configuration):
        if configuration != self.configuration:
            self.sign_out()
            self.configuration = configuration
            self.connection = GraphConnection(
                GraphConnectionState.DISCONNECTED
                if configuration
                else GraphConnectionState.NOT_CONFIGURED,
                configured_tenant_id=configuration.tenant_id if configuration else None,
            )

    def sign_out(self):
        self.invalidate()
        self.resolver = None
        self.resolutions.clear()
        self.resolutions.set_tenant(None)
        self.connection = GraphConnection(
            GraphConnectionState.DISCONNECTED
            if self.configuration
            else GraphConnectionState.NOT_CONFIGURED,
            configured_tenant_id=(
                self.configuration.tenant_id if self.configuration else None
            ),
        )
        return self.connection

    def connect(self):
        self.connect_started.set()
        self.connect_gate.wait(timeout=5)
        return self.connect_result


def _target(identifier: str = "user-1") -> TargetIdentity:
    return TargetIdentity(
        TargetType.USER,
        identifier,
        "User",
        f"{identifier}@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
    )


def _resolution(target, tenant, status=ResolutionStatus.VERIFIED):
    return LiveTargetResolution(target, status, tenant, NOW)


def _wait_until(qapp: QApplication, predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met before timeout")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_validate_live_returns_without_waiting_and_publishes_result(
    qapp: QApplication,
) -> None:
    gate = threading.Event()
    target = _target()
    service = ControllerService(
        BlockingResolver([(gate, _resolution(target, TENANT_A))])
    )
    controller = GraphStateController(service, thread_pool=BackgroundPool())
    started: list[str] = []
    completed: list[object] = []
    controller.operation_started.connect(started.append)
    controller.validation_completed.connect(completed.append)

    controller.validate_targets((target,))

    assert started == ["validate"]
    assert completed == []
    gate.set()
    _wait_until(qapp, lambda: bool(completed))

    assert service.resolutions.get(target).status is ResolutionStatus.VERIFIED


def test_stale_validation_after_sign_out_is_dropped(qapp: QApplication) -> None:
    gate = threading.Event()
    target = _target()
    targets = TargetSelectionStore()
    targets.add(target)
    resolver = BlockingResolver([(gate, _resolution(target, TENANT_A))])
    service = ControllerService(resolver)
    controller = GraphStateController(service, thread_pool=BackgroundPool())
    completed: list[object] = []
    controller.validation_completed.connect(completed.append)

    controller.validate_targets((target,))
    _wait_until(qapp, resolver.started[0].is_set)
    controller.sign_out()
    gate.set()
    time.sleep(0.05)
    qapp.processEvents()

    assert completed == []
    assert service.resolutions.snapshot() == ()
    assert targets.snapshot() == (target,)


def test_stale_connect_after_configuration_change_is_ignored(
    qapp: QApplication,
) -> None:
    service = ControllerService()
    service.connect_result = GraphConnection(
        GraphConnectionState.CONNECTED,
        TENANT_A,
        GraphSession(TENANT_A, None, "admin@example.test", None, frozenset(), NOW),
    )
    connections: list[GraphConnection] = []
    controller = GraphStateController(service, thread_pool=BackgroundPool())
    controller.connection_changed.connect(connections.append)

    controller.connect_graph()
    _wait_until(qapp, service.connect_started.is_set)
    controller.configure(GraphConfiguration(TENANT_B, CLIENT_B))
    service.connect_gate.set()
    time.sleep(0.05)
    qapp.processEvents()

    assert service.configuration == GraphConfiguration(TENANT_B, CLIENT_B)
    assert service.connection.state is GraphConnectionState.DISCONNECTED
    assert service.connection.configured_tenant_id == TENANT_B
    assert all(
        connection.state is not GraphConnectionState.CONNECTED
        for connection in connections
    )


def test_tenant_switch_drops_in_flight_validation(qapp: QApplication) -> None:
    gate = threading.Event()
    target = _target()
    resolver = BlockingResolver([(gate, _resolution(target, TENANT_A))])
    service = ControllerService(resolver)
    service.resolutions.set_tenant(TENANT_A)
    controller = GraphStateController(service, thread_pool=BackgroundPool())
    completed: list[object] = []
    controller.validation_completed.connect(completed.append)

    controller.validate_targets((target,))
    _wait_until(qapp, resolver.started[0].is_set)
    controller.configure(GraphConfiguration(TENANT_B, CLIENT_A))
    gate.set()
    time.sleep(0.05)
    qapp.processEvents()

    assert completed == []
    assert service.resolutions.snapshot() == ()
    assert service.connection.configured_tenant_id == TENANT_B


def test_latest_validation_request_wins(qapp: QApplication) -> None:
    first_gate = threading.Event()
    second_gate = threading.Event()
    target = _target()
    first = _resolution(target, TENANT_A, ResolutionStatus.NOT_FOUND)
    second = _resolution(target, TENANT_A, ResolutionStatus.VERIFIED)
    resolver = BlockingResolver([(first_gate, first), (second_gate, second)])
    service = ControllerService(resolver)
    service.resolutions.set_tenant(TENANT_A)
    controller = GraphStateController(service, thread_pool=BackgroundPool())
    completed: list[object] = []
    controller.validation_completed.connect(completed.append)

    controller.validate_targets((target,))
    _wait_until(qapp, resolver.started[0].is_set)
    controller.validate_targets((target,))
    _wait_until(qapp, resolver.started[1].is_set)
    second_gate.set()
    _wait_until(qapp, lambda: bool(completed))
    first_gate.set()
    time.sleep(0.05)
    qapp.processEvents()

    assert len(completed) == 1
    assert service.resolutions.get(target) is second
