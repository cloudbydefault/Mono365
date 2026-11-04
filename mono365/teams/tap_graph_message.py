"""Teams TAP messages as Graph HTML with native codeblock copy UX."""

from __future__ import annotations

import html
import json
import re
from typing import Any

from mono365.actions.ephemeral import EphemeralCredential
from mono365.teams.tap_card import MAX_TAP_SHARE_CARD_COUNT
from mono365.teams.tap_message import format_datetime_for_display, shareable_tap_credentials

_MAX_GRAPH_MESSAGE_BYTES = 28_000
_CODEBLOCK_OPEN = '<codeblock class="plaintext"><code>'
_CODEBLOCK_CLOSE = "</code></codeblock>"


class TapGraphHtmlMessageError(ValueError):
    """Graph HTML TAP message payload cannot be built safely."""


def build_tap_graph_html_message_body(
    credentials: tuple[EphemeralCredential, ...],
) -> dict[str, object]:
    """Build a chatMessage body using Teams-native Graph HTML code blocks."""

    taps = shareable_tap_credentials(credentials)
    if not taps:
        raise TapGraphHtmlMessageError(
            "No Temporary Access Pass credentials are available for a Graph HTML message."
        )
    if len(taps) > MAX_TAP_SHARE_CARD_COUNT:
        raise TapGraphHtmlMessageError(
            f"Graph HTML sharing supports at most {MAX_TAP_SHARE_CARD_COUNT} TAPs per message."
        )

    sections: list[str] = [
        _message_header_html(),
        "",
    ]
    for index, item in enumerate(taps, start=1):
        if index > 1:
            sections.extend(("", "<p>—</p>", ""))
        sections.append(_account_html_section(item, index=index))

    sections.extend(("", _message_footer_html()))
    content = "\n".join(section for section in sections if section is not None)
    _assert_single_codeblock_per_tap(content, tap_count=len(taps))
    body: dict[str, object] = {
        "body": {
            "contentType": "html",
            "content": content,
        }
    }
    _validate_graph_message_size(body)
    _assert_tap_secrets_in_html(content, taps)
    return body


def count_native_codeblocks(html_content: str) -> int:
    return html_content.count(_CODEBLOCK_OPEN)


def format_synthetic_native_graph_message_test_confirmation(
    *,
    destination_label: str,
    participant_summary: str,
) -> str:
    return (
        "Send the synthetic native TAP Graph HTML message to the verified Teams "
        "conversation?\n\n"
        f"Destination: {destination_label}\n"
        f"{participant_summary}\n\n"
        "Uses SYNTH-CARD-TEST-* only. Includes native code blocks with Copy. "
        "No real Temporary Access Pass credentials."
    )


def _message_header_html() -> str:
    return (
        "<p><strong>Mono365</strong></p>\n"
        "<p>Temporary Access Pass</p>"
    )


def _message_footer_html() -> str:
    return (
        "<p>Confidential credential — do not forward.</p>\n"
        "<p>This message may be removed after TAP expiration.</p>"
    )


def _account_html_section(item: EphemeralCredential, *, index: int) -> str:
    display_name = _html_text(_plain_field(item.target_display_name or "—"))
    upn = _html_text(_plain_field(item.target_upn or "—"))
    tap = _exact_tap_secret(item.secret_value)
    valid_from = _html_text(
        format_datetime_for_display(item.starts_at)
        if item.starts_at is not None
        else "—"
    )
    expiration = _html_text(
        format_datetime_for_display(item.expires_at)
        if item.expires_at is not None
        else "—"
    )
    one_time = _html_text(_one_time_label(item.is_usable_once))
    codeblock = _native_codeblock_html(tap)
    return (
        f"<p><strong>{index} · {display_name}</strong></p>\n"
        f"<p><strong>Account</strong><br>{display_name}</p>\n"
        f"<p><strong>UPN</strong><br>{upn}</p>\n"
        f"<p><strong>Credential</strong></p>\n"
        f"{codeblock}\n"
        f"<p><strong>Valid from</strong><br>{valid_from}</p>\n"
        f"<p><strong>Expiration</strong><br>{expiration}</p>\n"
        f"<p><strong>One-time use</strong><br>{one_time}</p>"
    )


def _native_codeblock_html(tap: str) -> str:
    return f'{_CODEBLOCK_OPEN}{html.escape(tap, quote=False)}{_CODEBLOCK_CLOSE}'


def _assert_single_codeblock_per_tap(content: str, *, tap_count: int) -> None:
    blocks = count_native_codeblocks(content)
    if blocks != tap_count:
        raise TapGraphHtmlMessageError(
            "Graph HTML message must include exactly one native code block per TAP."
        )


def _assert_tap_secrets_in_html(
    content: str,
    taps: tuple[EphemeralCredential, ...],
) -> None:
    for item in taps:
        block = _native_codeblock_html(_exact_tap_secret(item.secret_value))
        if content.count(block) != 1:
            raise TapGraphHtmlMessageError(
                "Each TAP must appear exactly once inside its own native code block."
            )


def _validate_graph_message_size(body: dict[str, object]) -> None:
    serialized = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    if len(serialized.encode("utf-8")) > _MAX_GRAPH_MESSAGE_BYTES:
        raise TapGraphHtmlMessageError(
            "Graph HTML message exceeds the supported Teams size limit."
        )


def _exact_tap_secret(value: str) -> str:
    if not value:
        raise TapGraphHtmlMessageError("Each TAP must include a non-empty credential value.")
    if value != value.strip():
        raise TapGraphHtmlMessageError(
            "Temporary Access Pass values with leading or trailing whitespace "
            "cannot be shared in a Graph HTML message."
        )
    return value


def _plain_field(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    return cleaned or "—"


def _html_text(value: str) -> str:
    return html.escape(value, quote=False)


def _one_time_label(value: bool | None) -> str:
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    return "—"
