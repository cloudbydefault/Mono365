"""Teams TAP message presentation formats (Checkpoint D)."""

from __future__ import annotations

from enum import Enum


class TapTeamsPresentationFormat(str, Enum):
    STANDARD_MESSAGE = "standard_message"
    RICH_ADAPTIVE_CARD = "rich_adaptive_card"

    def confirmation_label(self) -> str:
        if self is TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD:
            return "Rich card (Adaptive Card)"
        return "Standard message"

    @classmethod
    def from_combo_index(cls, index: int) -> TapTeamsPresentationFormat:
        if index == 1:
            return cls.RICH_ADAPTIVE_CARD
        return cls.STANDARD_MESSAGE
