"""Verified Teams message destinations (Checkpoint A: operator self-chat only)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TeamsDestinationKind(str, Enum):
    OPERATOR_SELF_CHAT = "operator_self_chat"
    VERIFIED_COWORKER_ONE_TO_ONE = "verified_coworker_one_to_one"


@dataclass(frozen=True, slots=True)
class TeamsDestination:
    kind: TeamsDestinationKind
    chat_id: str
    tenant_id: str
    operator_object_id: str
    label: str
    verification_summary: str

    def display_label(self) -> str:
        return self.label
