import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.graph.models import LiveTargetResolution, ResolutionStatus
from mono365.graph.store import LiveResolutionStore
from mono365.targets.models import TargetIdentity, TargetType
from mono365.ui.graph_state import GraphStateController


class BackgroundPool:
    def start(self, runnable):
        threading.Thread(target=runnable.run, daemon=True).start()


class BlockingResolver:
    def __init__(self, gate):
        self.gate = gate

    def resolve(self, target):
        self.gate.wait(timeout=5)
        return LiveTargetResolution(
            target,
            ResolutionStatus.VERIFIED,
            "11111111-1111-4111-8111-111111111111",
            datetime(2026, 9, 24, 10, 0),
        )


class Service:
    def __init__(self, resolver):
        self.resolver = resolver
        self.resolutions = LiveResolutionStore()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_validate_live_returns_without_waiting_and_publishes_result(
    qapp: QApplication,
) -> None:
    gate = threading.Event()
    service = Service(BlockingResolver(gate))
    controller = GraphStateController(service, thread_pool=BackgroundPool())
    target = TargetIdentity(
        TargetType.USER,
        "user-1",
        "User",
        "user@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        datetime(2026, 9, 24, 9, 0),
    )
    started: list[str] = []
    completed: list[object] = []
    controller.operation_started.connect(started.append)
    controller.validation_completed.connect(completed.append)

    controller.validate_targets((target,))

    assert started == ["validate"]
    assert completed == []
    gate.set()
    for _ in range(100):
        qapp.processEvents()
        if completed:
            break
        time.sleep(0.01)

    assert completed
    assert service.resolutions.get(target).status is ResolutionStatus.VERIFIED
