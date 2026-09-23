"""UI-independent command registration and matching."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Command:
    command_id: str
    label: str
    handler: Callable[[], None]
    keywords: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.command_id.strip() or not self.label.strip():
            raise ValueError("Command ID and label must not be empty")


class CommandRegistry:
    """Catalog shared by navigation and future operational commands."""

    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def register(self, command: Command) -> None:
        if command.command_id in self._commands:
            raise ValueError(f"Command already registered: {command.command_id}")
        self._commands[command.command_id] = command

    def execute(self, command_id: str) -> None:
        try:
            command = self._commands[command_id]
        except KeyError as error:
            raise KeyError(f"Unknown command: {command_id}") from error
        command.handler()

    def search(self, query: str = "") -> tuple[Command, ...]:
        words = tuple(query.casefold().split())
        commands = self._commands.values()
        if not words:
            return tuple(commands)

        return tuple(
            command
            for command in commands
            if all(
                word
                in " ".join(
                    (command.command_id, command.label, *command.keywords),
                ).casefold()
                for word in words
            )
        )
