"""Registration of action metadata independently from execution adapters."""

from __future__ import annotations

from mono365.actions.models import ActionDefinition


class ActionRegistry:
    """In-memory catalog of uniquely identified action definitions."""

    def __init__(self) -> None:
        self._definitions: dict[str, ActionDefinition] = {}

    def register(self, definition: ActionDefinition) -> None:
        if definition.action_id in self._definitions:
            raise ValueError(f"Action already registered: {definition.action_id}")
        self._definitions[definition.action_id] = definition

    def get(self, action_id: str) -> ActionDefinition:
        try:
            return self._definitions[action_id]
        except KeyError as error:
            raise KeyError(f"Unknown action: {action_id}") from error

    def all(self) -> tuple[ActionDefinition, ...]:
        return tuple(self._definitions.values())
