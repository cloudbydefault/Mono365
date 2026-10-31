"""Verified Teams message destinations (Checkpoint A)."""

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
    peer_object_id: str | None = None
    peer_user_principal_name: str | None = None
    peer_display_name: str | None = None

    def display_label(self) -> str:
        return self.label

    def participant_summary(
        self,
        *,
        operator_display_name: str | None,
        operator_upn: str | None,
    ) -> str:
        operator_line = operator_upn or operator_display_name or "Signed-in operator"
        if self.kind is TeamsDestinationKind.OPERATOR_SELF_CHAT:
            return f"Operator: {operator_line}"
        peer_line = self.peer_user_principal_name or self.peer_display_name or "Test user"
        return f"Operator: {operator_line}\nTest user: {peer_line}"
