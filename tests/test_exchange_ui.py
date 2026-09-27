"""Exchange Qt controller thread-boundary tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from mono365.exchange.models import ExchangeSessionStatus
from mono365.exchange.session import ExchangeSessionService
from mono365.ui.exchange_state import ExchangeStateController


def _service(running: bool = True) -> tuple[ExchangeSessionService, MagicMock]:
    worker = MagicMock()
    worker.is_running = running
    worker.instance_id = 1
    service = ExchangeSessionService(worker=worker)
    return service, worker


def test_disconnect_invalidates_before_async(qapp) -> None:
    service, _worker = _service(running=True)
    service._state.status = ExchangeSessionStatus.CONNECTED
    controller = ExchangeStateController(service)
    with patch.object(controller, "_start") as start:
        controller.disconnect_exchange()
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    start.assert_called_once()
    assert start.call_args[0][0] == "disconnect"
    assert start.call_args[0][1].__name__ == "teardown_remote_best_effort"


def test_graph_generation_invalidates_immediately(qapp) -> None:
    service, _worker = _service(running=False)
    controller = ExchangeStateController(service)
    controller.bind_graph_generation(2)
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED


def test_duplicate_disconnect_does_not_spawn_second_teardown(qapp) -> None:
    service, _worker = _service(running=True)
    service._state.status = ExchangeSessionStatus.CONNECTED
    controller = ExchangeStateController(service)
    with patch.object(controller, "_start") as start:
        controller.disconnect_exchange()
        epoch_after_first = service.lifecycle_epoch
        controller.disconnect_exchange()
    assert start.call_count == 1
    assert service.lifecycle_epoch == epoch_after_first
    assert controller.teardown_in_flight


def test_duplicate_disconnect_teardown_completion_accepted(qapp) -> None:
    service, _worker = _service(running=True)
    service._state.status = ExchangeSessionStatus.CONNECTED
    controller = ExchangeStateController(service)
    captured: dict[str, object] = {}

    def start(name, operation, **kwargs):
        captured["epoch"] = kwargs.get("operation_epoch")

    controller._start = start  # type: ignore[method-assign]
    controller.disconnect_exchange()
    teardown_epoch = captured["epoch"]
    assert controller.teardown_in_flight
    controller.disconnect_exchange()
    assert service.lifecycle_epoch == teardown_epoch
    emitted: list[object] = []
    controller.state_changed.connect(emitted.append)
    controller._complete(
        MagicMock(),
        "disconnect",
        None,
        controller._graph_generation,
        teardown_epoch,
    )
    assert not controller.teardown_in_flight
    assert emitted
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED


def test_graph_sign_out_duplicate_lifecycle_during_teardown(qapp) -> None:
    service, _worker = _service(running=True)
    service._state.status = ExchangeSessionStatus.CONNECTED
    controller = ExchangeStateController(service)
    captured: dict[str, object] = {}

    def start(name, operation, **kwargs):
        if name == "disconnect":
            captured["epoch"] = kwargs.get("operation_epoch")
            captured["graph_generation"] = kwargs.get("graph_generation")

    controller._start = start  # type: ignore[method-assign]
    controller.disconnect_exchange()
    teardown_epoch = captured["epoch"]
    controller.bind_graph_generation(2)
    assert service.lifecycle_epoch == teardown_epoch
    assert controller.teardown_in_flight
    emitted: list[object] = []
    controller.state_changed.connect(emitted.append)
    controller._complete(
        MagicMock(),
        "disconnect",
        None,
        captured["graph_generation"],
        teardown_epoch,
    )
    assert not controller.teardown_in_flight
    assert emitted


def test_connect_in_progress_graph_generation_still_invalidates(qapp) -> None:
    service, worker = _service(running=True)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    controller = ExchangeStateController(service)
    connect_epoch = service.begin_connect()
    service._state.status = ExchangeSessionStatus.AUTHENTICATING
    controller.bind_graph_generation(2)
    assert service.lifecycle_epoch > connect_epoch
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED


def test_normal_connect_commits_connected(qapp) -> None:
    service, worker = _service(running=True)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe

    def request(operation, *args, **kwargs):
        if operation in {"import_module", "connect_exchange"}:
            return MagicMock(ok=True, result={})
        if operation == "get_connection_information":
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
        raise AssertionError(operation)

    worker.request = request
    controller = ExchangeStateController(service)
    captured: dict[str, object] = {}

    def start(name, operation, **kwargs):
        captured["name"] = name
        captured["operation"] = operation
        captured.update(kwargs)

    controller._start = start  # type: ignore[method-assign]
    controller.connect_exchange(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
    )
    assert captured["name"] == "connect"
    operation = captured["operation"]
    assert callable(operation)
    operation()
    assert service.state.status is ExchangeSessionStatus.CONNECTED


def test_connect_then_disconnect_leaves_disconnected(qapp) -> None:
    service, worker = _service(running=True)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    controller = ExchangeStateController(service)
    captured: dict[str, object] = {}

    def request(operation, *args, **kwargs):
        if operation == "connect_exchange":
            controller.disconnect_exchange()
            return MagicMock(ok=True, result={})
        if operation in {"import_module", "disconnect_exchange"}:
            return MagicMock(ok=True, result={})
        if operation == "get_connection_information":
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
        raise AssertionError(operation)

    worker.request = request

    def start(name, operation, **kwargs):
        if name == "connect":
            captured["connect"] = operation
        return None

    controller._start = start  # type: ignore[method-assign]
    controller.connect_exchange(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
    )
    connect_op = captured["connect"]
    assert callable(connect_op)
    connect_op()
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    worker.shutdown.assert_called()


def test_connect_then_graph_generation_change_leaves_disconnected(qapp) -> None:
    service, worker = _service(running=True)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    controller = ExchangeStateController(service)
    captured: dict[str, object] = {}

    def request(operation, *args, **kwargs):
        if operation == "connect_exchange":
            controller.bind_graph_generation(2)
            return MagicMock(ok=True, result={})
        if operation in {"import_module", "disconnect_exchange"}:
            return MagicMock(ok=True, result={})
        if operation == "get_connection_information":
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
        raise AssertionError(operation)

    worker.request = request

    def start(name, operation, **kwargs):
        if name == "connect":
            captured["connect"] = operation

    controller._start = start  # type: ignore[method-assign]
    controller.connect_exchange(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
    )
    connect_op = captured["connect"]
    assert callable(connect_op)
    connect_op()
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
    assert service.state.bound_graph_tenant_id is None
    worker.shutdown.assert_called()


def test_disconnect_epoch_stable_and_completion_accepted(qapp) -> None:
    service, worker = _service(running=True)
    service._state.status = ExchangeSessionStatus.CONNECTED
    controller = ExchangeStateController(service)
    epoch_before = service.lifecycle_epoch
    captured: dict[str, object] = {}

    def start(name, operation, **kwargs):
        captured["name"] = name
        captured["operation"] = operation
        captured["epoch"] = kwargs.get("operation_epoch")

    controller._start = start  # type: ignore[method-assign]
    controller.disconnect_exchange()
    epoch_after_local = service.lifecycle_epoch
    assert epoch_after_local == epoch_before + 1
    assert captured["epoch"] == epoch_after_local
    assert controller._teardown_in_flight
    teardown_op = captured["operation"]
    assert callable(teardown_op)
    teardown_op()
    assert service.lifecycle_epoch == epoch_after_local
    emitted: list[object] = []
    controller.state_changed.connect(emitted.append)
    controller._complete(
        MagicMock(),
        "disconnect",
        None,
        controller._graph_generation,
        epoch_after_local,
    )
    assert not controller._teardown_in_flight
    assert emitted
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED


def test_reconnect_after_disconnect_teardown(qapp) -> None:
    service, worker = _service(running=True)
    probe = MagicMock(
        powershell_available=True,
        module_installed=True,
        module_version="3.0.0",
    )
    service.refresh_environment_probe = MagicMock(return_value=probe)
    service._state.environment = probe
    controller = ExchangeStateController(service)
    ops: dict[str, object] = {}

    def request(operation, *args, **kwargs):
        if operation in {"import_module", "connect_exchange", "disconnect_exchange"}:
            return MagicMock(ok=True, result={})
        if operation == "get_connection_information":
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
        raise AssertionError(operation)

    worker.request = request

    def start(name, operation, **kwargs):
        ops[name] = operation

    controller._start = start  # type: ignore[method-assign]
    controller.connect_exchange(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
    )
    connect_op = ops["connect"]
    assert callable(connect_op)
    connect_op()
    assert service.state.status is ExchangeSessionStatus.CONNECTED
    controller.disconnect_exchange()
    teardown_op = ops["disconnect"]
    assert callable(teardown_op)
    teardown_op()
    controller._complete(
        MagicMock(),
        "disconnect",
        None,
        controller._graph_generation,
        service.lifecycle_epoch,
    )
    assert not controller.teardown_in_flight
    controller.connect_exchange(
        user_principal_name="u@t.com",
        graph_tenant_id="t",
        graph_generation=1,
    )
    second_connect = ops["connect"]
    assert callable(second_connect)
    second_connect()
    assert service.state.status is ExchangeSessionStatus.CONNECTED


def test_connect_blocked_while_teardown_in_flight(qapp) -> None:
    service, _worker = _service(running=True)
    controller = ExchangeStateController(service)
    controller._teardown_in_flight = True
    with patch.object(controller, "_start") as start:
        controller.connect_exchange(
            user_principal_name="u@t.com",
            graph_tenant_id="t",
            graph_generation=1,
        )
    start.assert_not_called()


def test_stale_completion_signal_does_not_change_state(qapp) -> None:
    service, _worker = _service(running=True)
    controller = ExchangeStateController(service)
    controller.disconnect_exchange()
    current_epoch = service.lifecycle_epoch
    emitted: list[object] = []
    controller.state_changed.connect(emitted.append)
    controller._complete(
        MagicMock(),
        "connect",
        None,
        0,
        current_epoch - 1,
    )
    assert emitted == []
    assert service.state.status is ExchangeSessionStatus.DISCONNECTED
