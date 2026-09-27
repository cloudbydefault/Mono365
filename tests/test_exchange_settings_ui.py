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
