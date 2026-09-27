"""Exchange Qt controller thread-boundary tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from mono365.exchange.models import ExchangeSessionStatus
from mono365.ui.exchange_state import ExchangeStateController


def test_disconnect_invalidates_before_async(qapp) -> None:
    service = MagicMock()
    service.state = MagicMock(status=ExchangeSessionStatus.DISCONNECTED)
    controller = ExchangeStateController(service)
    with patch.object(controller, "_start") as start:
        controller.disconnect_exchange()
    service.invalidate_local_state.assert_called_once()
    start.assert_called_once()
    assert start.call_args[0][0] == "disconnect"


def test_graph_generation_invalidates_immediately(qapp) -> None:
    service = MagicMock()
    service.state = MagicMock(status=ExchangeSessionStatus.DISCONNECTED)
    service.worker_client.return_value = MagicMock(is_running=False)
    controller = ExchangeStateController(service)
    controller.bind_graph_generation(2)
    service.invalidate_local_state.assert_called()
