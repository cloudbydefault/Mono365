"""Graph HTML <codeblock> experiment helpers (legacy synthetic smoke test)."""

from __future__ import annotations

import json
import re
from typing import Any

from mono365.teams.tap_card import (
    TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
    build_teams_graph_adaptive_message_body,
    is_synthetic_tap_card_test_bundle,
    synthetic_tap_card_test_credentials,
)
from mono365.teams.tap_graph_message import (
    TapGraphHtmlMessageError,
    build_tap_graph_html_message_body,
    format_synthetic_native_graph_message_test_confirmation,
)

# Re-export for callers/tests.
TapGraphCodeblockError = TapGraphHtmlMessageError


def synthetic_graph_codeblock_test_secret() -> str:
    bundle = synthetic_tap_card_test_credentials()
    if not is_synthetic_tap_card_test_bundle(bundle):
        raise TapGraphHtmlMessageError("Synthetic test bundle is misconfigured.")
    return bundle[0].secret_value


_SYNTHETIC_PREFIX = "SYNTH-CARD-TEST-"


def require_synthetic_graph_codeblock_secret(value: str) -> str:
    if not value or not value.strip():
        raise TapGraphHtmlMessageError("A non-empty synthetic test value is required.")
    if value != value.strip():
        raise TapGraphHtmlMessageError("Synthetic test values must not include outer whitespace.")
    if not value.startswith(_SYNTHETIC_PREFIX):
        raise TapGraphHtmlMessageError(
            "Only SYNTH-CARD-TEST-* values may be sent through the Graph codeblock experiment."
        )
    return value


def format_synthetic_graph_codeblock_test_confirmation(
    *,
    destination_label: str,
    participant_summary: str,
) -> str:
    return format_synthetic_native_graph_message_test_confirmation(
        destination_label=destination_label,
        participant_summary=participant_summary,
    )


def build_synthetic_tap_graph_codeblock_message_body(
    synthetic_secret: str,
) -> dict[str, object]:
    """Build the native Graph HTML TAP layout for synthetic credentials only."""

    require_synthetic_graph_codeblock_secret(synthetic_secret)
    bundle = synthetic_tap_card_test_credentials()
    if bundle[0].secret_value != synthetic_secret:
        raise TapGraphHtmlMessageError("Synthetic secret does not match the test bundle.")
    return build_tap_graph_html_message_body(bundle)


def build_graph_codeblock_plus_adaptive_card_experiment_body(
    synthetic_secret: str,
    card: dict[str, Any],
    *,
    attachment_id: str = TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
) -> dict[str, object]:
    require_synthetic_graph_codeblock_secret(synthetic_secret)
    if not attachment_id.strip():
        raise TapGraphHtmlMessageError("Attachment identifier is required.")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", attachment_id):
        raise TapGraphHtmlMessageError("Attachment identifier is invalid.")
    html_body = build_synthetic_tap_graph_codeblock_message_body(synthetic_secret)
    content = str(html_body["body"]["content"])
    card_json = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
    combined_content = (
        f"{content}\n<attachment id=\"{attachment_id}\"></attachment>"
    )
    return {
        "body": {
            "contentType": "html",
            "content": combined_content,
        },
        "attachments": [
            {
                "id": attachment_id,
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": card_json,
            }
        ],
    }


def combined_message_duplicates_credential(
    *,
    synthetic_secret: str,
    card: dict[str, Any],
) -> bool:
    require_synthetic_graph_codeblock_secret(synthetic_secret)
    card_text = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
    return synthetic_secret in card_text


def adaptive_card_attachment_from_card(card: dict[str, Any]) -> dict[str, object]:
    return build_teams_graph_adaptive_message_body(card)
