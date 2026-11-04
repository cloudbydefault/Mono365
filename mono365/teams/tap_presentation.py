"""Teams TAP message presentation formats (Checkpoint D)."""

from __future__ import annotations

from enum import Enum


class TapTeamsPresentationFormat(str, Enum):
    STANDARD_MESSAGE = "standard_message"
    RICH_ADAPTIVE_CARD = "rich_adaptive_card"
    NATIVE_GRAPH_HTML = "native_graph_html"
    HYBRID_ADAPTIVE_CARD_COPY = "hybrid_adaptive_card_copy"

    def confirmation_label(self) -> str:
        if self is TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD:
            return "Rich card (Adaptive Card)"
        if self is TapTeamsPresentationFormat.NATIVE_GRAPH_HTML:
            return "Native message (Graph HTML code block)"
        if self is TapTeamsPresentationFormat.HYBRID_ADAPTIVE_CARD_COPY:
            return "Hybrid card + native Copy (Adaptive Card + code block)"
        return "Standard message"

    @classmethod
    def from_combo_index(cls, index: int) -> TapTeamsPresentationFormat:
        if index == 1:
            return cls.RICH_ADAPTIVE_CARD
        if index == 2:
            return cls.NATIVE_GRAPH_HTML
        if index == 3:
            return cls.HYBRID_ADAPTIVE_CARD_COPY
        return cls.STANDARD_MESSAGE
