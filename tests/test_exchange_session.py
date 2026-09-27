"""Exchange session service tests (mocked worker)."""

from __future__ import annotations

from unittest.mock import MagicMock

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


def test_teardown_remote_does_not_increment_lifecycle_epoch() -> None:
    worker = MagicMock()
    worker.is_running = True
    service = ExchangeSessionService(worker=worker)
    service.invalidate_local_state()
    epoch = service.lifecycle_epoch
    service.teardown_remote_best_effort()
    assert service.lifecycle_epoch == epoch
    worker.shutdown.assert_called_once()


def test_disconnect_best_effort_invalidates_once_then_teardown() -> None:
    worker = MagicMock()
    worker.is_running = True
    service = ExchangeSessionService(worker=worker)
    start_epoch = service.lifecycle_epoch
    service.disconnect_best_effort()
    assert service.lifecycle_epoch == start_epoch + 1
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    worker.shutdown.assert_called_once()


def test_shutdown_bounded_uses_worker_bounded_path() -> None:
    worker = MagicMock()
    worker.is_running = True
    service = ExchangeSessionService(worker=worker)
    service.shutdown_bounded(wait_s=0.1)
    worker.shutdown_bounded.assert_called_once_with(wait_s=0.1)
    worker.request.assert_not_called()


def _ready_service(worker: MagicMock) -> ExchangeSessionService:
    service = ExchangeSessionService(worker=worker)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    return service


def _connected_response() -> MagicMock:
    return MagicMock(
        ok=True,
        result={
            "connections": [
                {
                    "state": "Connected",
                    "tenant_id": "t",
                    "user_principal_name": "u@t.com",
                    "connection_id": "1",
                }
            ]
        },
    )


def test_stale_connect_after_disconnect_does_not_stay_connected() -> None:
    worker = MagicMock()
    worker.is_running = True
    worker.instance_id = 7
    service = _ready_service(worker)

    def request(operation, *args, **kwargs):
        if operation == "connect_exchange":
            service.invalidate_local_state()
            return MagicMock(ok=True, result={})
        if operation in {"import_module", "disconnect_exchange"}:
            return MagicMock(ok=True, result={})
        if operation == "get_connection_information":
            return _connected_response()
        raise AssertionError(operation)

    worker.request = request
    epoch = service.begin_connect()
    service.connect(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
        lifecycle_epoch=epoch,
    )
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    worker.shutdown.assert_called()


def test_current_connect_still_connects() -> None:
    worker = MagicMock()
    worker.is_running = True
    worker.instance_id = 1

    def request(operation, *args, **kwargs):
        if operation in {"import_module", "connect_exchange"}:
            return MagicMock(ok=True, result={})
        if operation == "get_connection_information":
            return _connected_response()
        raise AssertionError(operation)

    worker.request = request
    service = _ready_service(worker)
    epoch = service.begin_connect()
    service.connect(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
        lifecycle_epoch=epoch,
    )
    assert service.state.status is ExchangeSessionStatus.CONNECTED
    worker.shutdown.assert_not_called()


def test_stale_connect_does_not_shutdown_newer_worker_instance() -> None:
    worker = MagicMock()
    worker.is_running = True
    worker.instance_id = 1
    service = _ready_service(worker)

    def request(operation, *args, **kwargs):
        if operation == "connect_exchange":
            worker.instance_id = 2
            service.invalidate_local_state()
            return MagicMock(ok=True, result={})
        if operation in {"import_module", "get_connection_information"}:
            if operation == "get_connection_information":
                return _connected_response()
            return MagicMock(ok=True, result={})
        raise AssertionError(operation)

    worker.request = request
    epoch = service.begin_connect()
    service.connect(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
        lifecycle_epoch=epoch,
    )
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    worker.shutdown.assert_not_called()
