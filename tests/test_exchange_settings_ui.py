"""Settings view Exchange button busy-state tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.ui.views.settings import SettingsView


def test_exchange_connect_busy_label(qapp) -> None:
    view = SettingsView.__new__(SettingsView)
    view.exchange_connect_button = type(
        "Btn",
        (),
        {
            "setEnabled": lambda self, _v: None,
            "setText": lambda self, t: setattr(self, "text", t),
            "text": "Connect Exchange Online",
        },
    )()
    view.exchange_disconnect_button = type(
        "Btn",
        (),
        {"setEnabled": lambda self, _v: None},
    )()
    view.set_exchange_operation_started("connect")
    assert view.exchange_connect_button.text == "Connecting…"


def test_exchange_disconnect_busy_label(qapp) -> None:
    view = SettingsView.__new__(SettingsView)
    view.exchange_connect_button = type(
        "Btn",
        (),
        {
            "setEnabled": lambda self, _v: None,
            "setText": lambda self, t: setattr(self, "text", t),
            "text": "Connect Exchange Online",
        },
    )()
    view.exchange_disconnect_button = type(
        "Btn",
        (),
        {"setEnabled": lambda self, _v: None},
    )()
    view.set_exchange_operation_started("disconnect")
    assert view.exchange_connect_button.text == "Disconnecting…"


def test_exchange_idle_after_teardown_completes(qapp) -> None:
    from mono365.exchange.models import ExchangeSessionStatus
    from mono365.exchange.session import ExchangeSessionService
    from mono365.ui.exchange_state import ExchangeStateController

    service, _worker = _service_like()
    service._state.status = ExchangeSessionStatus.CONNECTED
    controller = ExchangeStateController(service)
    view = _minimal_settings_view()
    teardown_epoch: int | None = None

    def start(name, operation, **kwargs):
        nonlocal teardown_epoch
        if name == "disconnect":
            teardown_epoch = kwargs.get("operation_epoch")

    controller._start = start  # type: ignore[method-assign]
    controller.disconnect_exchange()
    controller.disconnect_exchange()
    assert teardown_epoch is not None
    _apply_exchange_controls(view, controller, connected=False)
    controller._complete(
        __import__("unittest.mock", fromlist=["MagicMock"]).MagicMock(),
        "disconnect",
        None,
        controller._graph_generation,
        teardown_epoch,
    )
    _apply_exchange_controls(view, controller, connected=False)
    assert view.exchange_connect_button.text == "Connect Exchange Online"
    assert view.exchange_connect_button.enabled is True
    assert view.exchange_disconnect_button.enabled is False


def _service_like():
    from unittest.mock import MagicMock

    from mono365.exchange.session import ExchangeSessionService

    worker = MagicMock()
    worker.is_running = True
    worker.instance_id = 1
    return ExchangeSessionService(worker=worker), worker


def _minimal_settings_view():
    class Btn:
        def __init__(self) -> None:
            self.text = "Connect Exchange Online"
            self.enabled = True

        def setEnabled(self, value: bool) -> None:
            self.enabled = value

        def setText(self, text: str) -> None:
            self.text = text

    view = type("View", (), {})()
    view.exchange_connect_button = Btn()
    view.exchange_disconnect_button = Btn()

    def set_exchange_operation_started(operation: str) -> None:
        view.exchange_disconnect_button.setEnabled(False)
        view.exchange_connect_button.setEnabled(False)
        if operation == "disconnect":
            view.exchange_connect_button.setText("Disconnecting…")

    def reset_exchange_operation_buttons(connected: bool) -> None:
        view.exchange_connect_button.setText("Connect Exchange Online")
        view.exchange_connect_button.setEnabled(True)
        view.exchange_disconnect_button.setEnabled(connected)

    view.set_exchange_operation_started = set_exchange_operation_started
    view.reset_exchange_operation_buttons = reset_exchange_operation_buttons
    return view


def _apply_exchange_controls(view, controller, *, connected: bool) -> None:
    if controller.teardown_in_flight:
        view.set_exchange_operation_started("disconnect")
    else:
        view.reset_exchange_operation_buttons(connected=connected)


def test_exchange_reset_after_disconnect(qapp) -> None:
    view = SettingsView.__new__(SettingsView)
    enabled: dict[str, bool] = {}

    class Btn:
        def __init__(self, name: str) -> None:
            self._name = name
            self.text = "Connect Exchange Online"

        def setEnabled(self, value: bool) -> None:
            enabled[self._name] = value

        def setText(self, text: str) -> None:
            self.text = text

    view.exchange_connect_button = Btn("connect")
    view.exchange_disconnect_button = Btn("disconnect")
    view.reset_exchange_operation_buttons(connected=False)
    assert view.exchange_connect_button.text == "Connect Exchange Online"
    assert enabled.get("connect") is True
    assert enabled["disconnect"] is False
