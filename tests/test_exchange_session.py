"""Exchange session service tests (mocked worker)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mono365.exchange.errors import ExchangeSessionError
from mono365.exchange.models import ExchangeSessionStatus
from mono365.exchange.module_version import module_version_supported
from mono365.exchange.session import ExchangeSessionService


def test_module_version_gate() -> None:
    assert not module_version_supported("2.9.9")
    assert module_version_supported("3.0.0")
    assert module_version_supported("3.4.1")


def test_connect_requires_connected_state() -> None:
    worker = MagicMock()
    worker.is_running = True
    worker.request.side_effect = [
        MagicMock(ok=True, result={}),
        MagicMock(ok=True, result={}),
        MagicMock(
            ok=True,
            result={
                "connections": [
                    {
                        "state": "Disconnected",
                        "tenant_id": "t",
                        "user_principal_name": "u@t.com",
                        "connection_id": "1",
                    }
                ]
            },
        ),
    ]
    service = ExchangeSessionService(worker=worker)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.1.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    service.connect(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
    )
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    assert service.state.last_error is not None


def test_wrong_tenant_disconnects() -> None:
    worker = MagicMock()
    worker.is_running = True
    worker.request.side_effect = [
        MagicMock(ok=True, result={}),
        MagicMock(ok=True, result={}),
        MagicMock(
            ok=True,
            result={
                "connections": [
                    {
                        "state": "Connected",
                        "tenant_id": "wrong",
                        "user_principal_name": "u@t.com",
                        "connection_id": "1",
                    }
                ]
            },
        ),
        MagicMock(ok=True, result={}),
    ]
    service = ExchangeSessionService(worker=worker)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    service.connect(
        user_principal_name="u@t.com",
        graph_tenant_id="expected",
        graph_generation=1,
    )
    assert service.state.status is ExchangeSessionStatus.WRONG_TENANT


def test_invalidate_clears_binding() -> None:
    service = ExchangeSessionService()
    service._state.status = ExchangeSessionStatus.CONNECTED
    service._state.bound_graph_tenant_id = "t"
    service.invalidate_local_state()
    assert service.state.bound_graph_tenant_id is None
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED


def test_shutdown_bounded_calls_worker_shutdown() -> None:
    worker = MagicMock()
    worker.is_running = True
    worker.request.side_effect = ExchangeSessionError("timeout", code="timeout")
    service = ExchangeSessionService(worker=worker)
    service.shutdown_bounded(wait_s=0.1)
    worker.shutdown.assert_called_once()
