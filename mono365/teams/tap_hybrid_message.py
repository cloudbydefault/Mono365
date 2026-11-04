"""Hybrid Teams message: Adaptive Card shell + native Graph HTML codeblock Copy."""

from __future__ import annotations

import html
import json
import re
from enum import Enum
from typing import Any

from mono365.actions.ephemeral import EphemeralCredential
from mono365.teams.tap_card import (
    MAX_TAP_SHARE_CARD_COUNT,
    TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
    TapAdaptiveCardCredentialDisplay,
    TapAdaptiveCardError,
    build_tap_adaptive_card,
    is_synthetic_tap_card_test_bundle,
    synthetic_tap_card_test_credentials,
    validate_tap_card_graph_payload_size,
)
from mono365.teams.tap_graph_message import (
    count_native_codeblocks,
)
from mono365.teams.tap_message import shareable_tap_credentials

_CODEBLOCK_OPEN = '<codeblock class="plaintext"><code>'
_CODEBLOCK_CLOSE = "</code></codeblock>"
_MAX_HYBRID_MESSAGE_BYTES = 28_000


class TapHybridMessageError(ValueError):
    """Hybrid Adaptive Card + Graph HTML message cannot be built safely."""


class HybridCodeblockPlacement(str, Enum):
    """Where native credential blocks sit relative to the Adaptive Card attachment."""

    BEFORE_ATTACHMENT = "before_attachment"
    AFTER_ATTACHMENT = "after_attachment"


def format_synthetic_hybrid_card_copy_test_confirmation(
    *,
    destination_label: str,
    participant_summary: str,
) -> str:
    return (
        "Send the synthetic hybrid Teams message (Adaptive Card layout + native "
        "Copy credential) to the verified conversation?\n\n"
        f"Destination: {destination_label}\n"
        f"{participant_summary}\n\n"
        "Uses SYNTH-CARD-TEST-* only. The pass is not embedded in the card JSON. "
        "No real Temporary Access Pass credentials."
    )


def build_tap_hybrid_graph_message_body(
    credentials: tuple[EphemeralCredential, ...],
    *,
    placement: HybridCodeblockPlacement = HybridCodeblockPlacement.AFTER_ATTACHMENT,
    attachment_id: str = TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
) -> dict[str, object]:
    """One chatMessage: Adaptive Card presentation + native HTML code blocks."""

    taps = shareable_tap_credentials(credentials)
    if not taps:
        raise TapHybridMessageError(
            "No Temporary Access Pass credentials are available for a hybrid message."
        )
    if len(taps) > MAX_TAP_SHARE_CARD_COUNT:
        raise TapHybridMessageError(
            f"Hybrid sharing supports at most {MAX_TAP_SHARE_CARD_COUNT} TAPs per message."
        )

    try:
        card = build_tap_adaptive_card(
            taps,
            credential_display=TapAdaptiveCardCredentialDisplay.EXTERNAL_NATIVE_CODEBLOCK,
        )
    except TapAdaptiveCardError as error:
        raise TapHybridMessageError(str(error)) from error

    _assert_tap_secrets_absent_from_card(card, taps)
    codeblock_html = _paired_native_codeblock_html(taps)
    attachment_tag = f'<attachment id="{attachment_id}"></attachment>'
    if placement is HybridCodeblockPlacement.BEFORE_ATTACHMENT:
        content = f"{codeblock_html}\n{attachment_tag}"
    else:
        content = f"{attachment_tag}\n{codeblock_html}"

    _assert_single_codeblock_per_tap(content, tap_count=len(taps))
    _assert_tap_secrets_in_html(content, taps)

    if not attachment_id.strip():
        raise TapHybridMessageError("Attachment identifier is required.")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", attachment_id):
        raise TapHybridMessageError("Attachment identifier is invalid.")

    card_json = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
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
    _validate_hybrid_message_size(body)
    _assert_each_secret_once_in_payload(body, taps)
    return body


def build_synthetic_tap_hybrid_graph_message_body(
    *,
    placement: HybridCodeblockPlacement = HybridCodeblockPlacement.AFTER_ATTACHMENT,
) -> dict[str, object]:
    bundle = synthetic_tap_card_test_credentials()
    if not is_synthetic_tap_card_test_bundle(bundle):
        raise TapHybridMessageError("Synthetic hybrid test credentials are misconfigured.")
    return build_tap_hybrid_graph_message_body(bundle, placement=placement)


def adaptive_card_excludes_tap_secrets(
    card: dict[str, Any],
    credentials: tuple[EphemeralCredential, ...],
) -> bool:
    return _tap_secrets_absent_from_card(card, shareable_tap_credentials(credentials))


def _paired_native_codeblock_html(taps: tuple[EphemeralCredential, ...]) -> str:
    sections: list[str] = [
        "<p><strong>Credential</strong> (Teams Copy)</p>",
    ]
    for index, item in enumerate(taps, start=1):
        if index > 1:
            sections.append("<p>—</p>")
        display_name = _html_text(_plain_field(item.target_display_name or "—"))
        sections.append(f"<p><strong>{index} · {display_name}</strong></p>")
        sections.append(_native_codeblock_html(_exact_tap_secret(item.secret_value)))
    return "\n".join(sections)


def _native_codeblock_html(tap: str) -> str:
    return f"{_CODEBLOCK_OPEN}{html.escape(tap, quote=False)}{_CODEBLOCK_CLOSE}"


def _assert_single_codeblock_per_tap(content: str, *, tap_count: int) -> None:
    blocks = count_native_codeblocks(content)
    if blocks != tap_count:
        raise TapHybridMessageError(
            "Hybrid message must include exactly one native code block per TAP."
        )


def _assert_tap_secrets_in_html(
    content: str,
    taps: tuple[EphemeralCredential, ...],
) -> None:
    for item in taps:
        block = _native_codeblock_html(_exact_tap_secret(item.secret_value))
        if content.count(block) != 1:
            raise TapHybridMessageError(
                "Each TAP must appear exactly once inside its own native code block."
            )


def _assert_tap_secrets_absent_from_card(
    card: dict[str, Any],
    taps: tuple[EphemeralCredential, ...],
) -> None:
    if not _tap_secrets_absent_from_card(card, taps):
        raise TapHybridMessageError(
            "Adaptive Card JSON must not contain Temporary Access Pass credential values."
        )


def _tap_secrets_absent_from_card(
    card: dict[str, Any],
    taps: tuple[EphemeralCredential, ...],
) -> bool:
    card_text = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
    for item in taps:
        secret = _exact_tap_secret(item.secret_value)
        if secret in card_text:
            return False
    return True


def _assert_each_secret_once_in_payload(
    body: dict[str, object],
    taps: tuple[EphemeralCredential, ...],
) -> None:
    serialized = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    for item in taps:
        secret = _exact_tap_secret(item.secret_value)
        if serialized.count(secret) != 1:
            raise TapHybridMessageError(
                "Each TAP must appear exactly once in the hybrid message payload."
            )


def _validate_hybrid_message_size(body: dict[str, object]) -> None:
    try:
        validate_tap_card_graph_payload_size(body)
    except TapAdaptiveCardError as error:
        raise TapHybridMessageError(str(error)) from error
    serialized = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    if len(serialized.encode("utf-8")) > _MAX_HYBRID_MESSAGE_BYTES:
        raise TapHybridMessageError(
            "Hybrid message exceeds the supported Teams size limit."
        )


def _exact_tap_secret(value: str) -> str:
    if not value:
        raise TapHybridMessageError("Each TAP must include a non-empty credential value.")
    if value != value.strip():
        raise TapHybridMessageError(
            "Temporary Access Pass values with leading or trailing whitespace "
            "cannot be shared in a hybrid message."
        )
    return value


def _plain_field(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    return cleaned or "—"


def _html_text(value: str) -> str:
    return html.escape(value, quote=False)
