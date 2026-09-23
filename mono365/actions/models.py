"""Domain metadata for actions; no execution behavior belongs here."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


_ACTION_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")


class RiskLevel(Enum):
    """Operator-impact classification for an action."""

    READ_ONLY = "read_only"
    STANDARD = "standard"
    SENSITIVE = "sensitive"
    DESTRUCTIVE = "destructive"


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """Static contract presented before a future action can be executed."""

    action_id: str
    label: str
    target_type: str
    required_graph_scopes: tuple[str, ...]
    risk_level: RiskLevel
    supports_bulk: bool = False
    preview_required: bool = True
    supports_verification: bool = True

    def __post_init__(self) -> None:
        if _ACTION_ID.fullmatch(self.action_id) is None:
            raise ValueError("Action ID must be a stable lowercase identifier")
        if not self.label.strip():
            raise ValueError("Action label must not be empty")
        if not self.target_type.strip():
            raise ValueError("Action target type must not be empty")
        if any(not scope.strip() for scope in self.required_graph_scopes):
            raise ValueError("Graph scopes must not contain empty values")
        if len(set(self.required_graph_scopes)) != len(self.required_graph_scopes):
            raise ValueError("Graph scopes must not contain duplicates")
        if self.risk_level is RiskLevel.DESTRUCTIVE and not self.preview_required:
            raise ValueError("Destructive actions must require a preview")
