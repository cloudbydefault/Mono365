import pytest

from mono365.ui.commands import Command, CommandRegistry


def test_command_registration_search_and_execution() -> None:
    calls: list[str] = []
    registry = CommandRegistry()
    registry.register(
        Command(
            command_id="navigate.action_center",
            label="Go to Action Center",
            handler=lambda: calls.append("action_center"),
            keywords=("operations",),
        )
    )
    registry.register(
        Command(
            command_id="navigate.settings",
            label="Go to Settings",
            handler=lambda: calls.append("settings"),
        )
    )

    matches = registry.search("action operations")
    registry.execute(matches[0].command_id)

    assert [command.label for command in matches] == ["Go to Action Center"]
    assert calls == ["action_center"]


def test_duplicate_command_registration_is_rejected() -> None:
    registry = CommandRegistry()
    command = Command("navigate.home", "Go to Home", lambda: None)
    registry.register(command)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(command)


def test_unknown_command_execution_is_rejected() -> None:
    with pytest.raises(KeyError, match="Unknown command"):
        CommandRegistry().execute("missing")
