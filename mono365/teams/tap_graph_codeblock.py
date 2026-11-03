"""Graph HTML <codeblock> experiment for synthetic TAP copy UX (not Adaptive Cards)."""

from __future__ import annotations

import html
import json
import re
from typing import Any

from mono365.teams.tap_card import (
    TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
    build_teams_graph_adaptive_message_body,
    is_synthetic_tap_card_test_bundle,
    synthetic_tap_card_test_credentials,
)

_SYNTHETIC_PREFIX = "SYNTH-CARD-TEST-"
_MAX_GRAPH_MESSAGE_BYTES = 28_000


class TapGraphCodeblockError(ValueError):
    """Graph HTML code block payload cannot be built safely."""


def synthetic_graph_codeblock_test_secret() -> str:
    """Fixed synthetic secret for Graph codeblock experiments only."""

    bundle = synthetic_tap_card_test_credentials()
    if not is_synthetic_tap_card_test_bundle(bundle):
        raise TapGraphCodeblockError("Synthetic test bundle is misconfigured.")
    return bundle[0].secret_value


def require_synthetic_graph_codeblock_secret(value: str) -> str:
    if not value or not value.strip():
        raise TapGraphCodeblockError("A non-empty synthetic test value is required.")
    if value != value.strip():
        raise TapGraphCodeblockError("Synthetic test values must not include outer whitespace.")
    if not value.startswith(_SYNTHETIC_PREFIX):
        raise TapGraphCodeblockError(
            "Only SYNTH-CARD-TEST-* values may be sent through the Graph codeblock experiment."
        )
    return value


def format_synthetic_graph_codeblock_test_confirmation(
    *,
    destination_label: str,
    participant_summary: str,
) -> str:
    return (
        "Send a synthetic Microsoft Graph HTML code block to the verified Teams "
        "conversation?\n\n"
        f"Destination: {destination_label}\n"
        f"{participant_summary}\n\n"
        "Uses SYNTH-CARD-TEST-* only. No real Temporary Access Pass credentials. "
        "This is separate from production Adaptive Card sharing."
    )


def build_synthetic_tap_graph_codeblock_message_body(
    synthetic_secret: str,
) -> dict[str, object]:
    """Build a chatMessage body with Teams-native Graph HTML codeblock."""

    secret = require_synthetic_graph_codeblock_secret(synthetic_secret)
    escaped = html.escape(secret, quote=False)
    content = (
        "<p><strong>Mono365 synthetic copy UX experiment</strong><br>"
        "Microsoft Graph HTML <codeblock> (not an Adaptive Card element). "
        "Inspect whether Teams shows a built-in Copy control.</p>\n"
        f'<codeblock class="plaintext"><code>{escaped}</code></codeblock>'
    )
    body: dict[str, object] = {
        "body": {
            "contentType": "html",
            "content": content,
        }
    }
    _validate_graph_message_size(body)
    return body


def build_graph_codeblock_plus_adaptive_card_experiment_body(
    synthetic_secret: str,
    card: dict[str, Any],
    *,
    attachment_id: str = TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
) -> dict[str, object]:
    """
    Structural experiment: HTML codeblock and Adaptive Card attachment in one message.

    Not used for sends — duplicates the synthetic credential when the card also embeds it.
    """

    secret = require_synthetic_graph_codeblock_secret(synthetic_secret)
    if not attachment_id.strip():
        raise TapGraphCodeblockError("Attachment identifier is required.")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", attachment_id):
        raise TapGraphCodeblockError("Attachment identifier is invalid.")
    escaped = html.escape(secret, quote=False)
    card_json = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
    content = (
        "<p>Combined experiment (documentation only).</p>\n"
        f'<codeblock class="plaintext"><code>{escaped}</code></codeblock>\n'
        f'<attachment id="{attachment_id}"></attachment>'
    )
    body: dict[str, object] = {
        "body": {
            "contentType": "html",
            "content": content,
        },
        "attachments": [
            {
                "id": attachment_id,
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": card_json,
            }
        ],
    }
    return body


def combined_message_duplicates_credential(
    *,
    synthetic_secret: str,
    card: dict[str, Any],
) -> bool:
    """True when both the HTML codeblock and Adaptive Card JSON contain the same secret."""

    require_synthetic_graph_codeblock_secret(synthetic_secret)
    card_text = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
    return synthetic_secret in card_text


def adaptive_card_attachment_from_card(card: dict[str, Any]) -> dict[str, object]:
    """Helper for coexistence tests (reuses production attachment builder)."""

    return build_teams_graph_adaptive_message_body(card)


def _validate_graph_message_size(body: dict[str, object]) -> None:
    serialized = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    if len(serialized.encode("utf-8")) > _MAX_GRAPH_MESSAGE_BYTES:
        raise TapGraphCodeblockError(
            "Graph codeblock message exceeds the supported Teams size limit."
        )
