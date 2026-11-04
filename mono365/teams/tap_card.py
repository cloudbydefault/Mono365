"""Adaptive Card payload for Teams TAP sharing (schema 1.5)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.teams.tap_message import format_datetime_for_display, shareable_tap_credentials

ADAPTIVE_CARD_SCHEMA = "http://adaptivecards.io/schemas/adaptive-card.json"
ADAPTIVE_CARD_VERSION = "1.5"
TAP_ADAPTIVE_CARD_ATTACHMENT_ID = "Mono365TapShareCard001"
MAX_TAP_SHARE_CARD_COUNT = 10
MAX_TAP_CARD_GRAPH_PAYLOAD_BYTES = 28_000

_SYNTHETIC_TAP_PREFIX = "SYNTH-CARD-TEST-"
_ACCOUNT_CONTAINER_ID_PREFIX = "Mono365TapAccount"
_CARD_TITLE_TEXT = "🔐 Mono365"
_EXTERNAL_COPY_INSTRUCTION = (
    "Copy the Temporary Access Pass from the code block immediately below this card."
)


class TapAdaptiveCardCredentialDisplay(str, Enum):
    """How each TAP secret is rendered inside the card (copy UX study + production)."""

    CODE_BLOCK = "code_block"
    INPUT_TEXT = "input_text"
    TEXT_BLOCK = "text_block"
    EXTERNAL_NATIVE_CODEBLOCK = "external_native_codeblock"


# Production: bordered monospace TextBlock (non-editable, schema-valid, selectable in Teams).
# Input.Text has no read-only property in Adaptive Cards 1.5 and appears editable.
DEFAULT_TAP_CREDENTIAL_DISPLAY = TapAdaptiveCardCredentialDisplay.TEXT_BLOCK


class TapAdaptiveCardError(ValueError):
    """Adaptive Card payload cannot be built or sent safely."""


def synthetic_tap_card_test_credentials() -> tuple[EphemeralCredential, ...]:
    """Fixed synthetic credentials for Adaptive Card rendering tests only."""

    now = datetime.now(timezone.utc)
    expires = now.replace(microsecond=0) + timedelta(hours=2)
    return (
        EphemeralCredential(
            operation_id="synthetic-card-test",
            target_object_id="00000000-0000-4000-8000-000000000001",
            target_upn="synthetic.card.test@example.test",
            target_display_name="Synthetic Card Test User",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=f"{_SYNTHETIC_TAP_PREFIX}0001",
            starts_at=now,
            expires_at=expires,
            is_usable_once=True,
        ),
    )


def synthetic_tap_card_two_account_test_credentials() -> tuple[EphemeralCredential, ...]:
    """Two fixed synthetic TAPs for hybrid pairing tests in Settings only."""

    now = datetime.now(timezone.utc)
    expires = now.replace(microsecond=0) + timedelta(hours=2)
    return (
        EphemeralCredential(
            operation_id="synthetic-card-test-a",
            target_object_id="00000000-0000-4000-8000-000000000001",
            target_upn="synthetic.card.test.a@example.test",
            target_display_name="Synthetic Card Test User A",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=f"{_SYNTHETIC_TAP_PREFIX}0001",
            starts_at=now,
            expires_at=expires,
            is_usable_once=True,
        ),
        EphemeralCredential(
            operation_id="synthetic-card-test-b",
            target_object_id="00000000-0000-4000-8000-000000000002",
            target_upn="synthetic.card.test.b@example.test",
            target_display_name="Synthetic Card Test User B",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=f"{_SYNTHETIC_TAP_PREFIX}0002",
            starts_at=now,
            expires_at=expires,
            is_usable_once=True,
        ),
    )


def format_synthetic_adaptive_card_test_confirmation(
    *,
    destination_label: str,
    participant_summary: str,
) -> str:
    """Operator-facing confirmation text (no credential values)."""

    return (
        "Send a clearly labeled synthetic TAP Adaptive Card to the verified "
        "Teams conversation?\n\n"
        f"Destination: {destination_label}\n"
        f"{participant_summary}\n\n"
        "No real generated TAP credentials are included."
    )


def is_synthetic_tap_card_test_bundle(
    credentials: tuple[EphemeralCredential, ...],
) -> bool:
    taps = shareable_tap_credentials(credentials)
    if len(taps) != 1:
        return False
    secret = taps[0].secret_value
    return secret.startswith(_SYNTHETIC_TAP_PREFIX)


def is_synthetic_tap_hybrid_two_account_test_bundle(
    credentials: tuple[EphemeralCredential, ...],
) -> bool:
    taps = shareable_tap_credentials(credentials)
    if len(taps) != 2:
        return False
    expected = synthetic_tap_card_two_account_test_credentials()
    if len(expected) != 2:
        return False
    for actual, reference in zip(taps, expected, strict=True):
        if actual.secret_value != reference.secret_value:
            return False
        if not actual.secret_value.startswith(_SYNTHETIC_TAP_PREFIX):
            return False
    return True


def build_tap_adaptive_card(
    credentials: tuple[EphemeralCredential, ...],
    *,
    credential_display: TapAdaptiveCardCredentialDisplay = DEFAULT_TAP_CREDENTIAL_DISPLAY,
) -> dict[str, Any]:
    taps = shareable_tap_credentials(credentials)
    if not taps:
        raise TapAdaptiveCardError(
            "No Temporary Access Pass credentials are available for an Adaptive Card."
        )
    if len(taps) > MAX_TAP_SHARE_CARD_COUNT:
        raise TapAdaptiveCardError(
            f"Adaptive Card sharing supports at most {MAX_TAP_SHARE_CARD_COUNT} TAPs per message."
        )

    body: list[dict[str, Any]] = [
        *_card_header_blocks(),
        {
            "type": "TextBlock",
            "text": _card_intro_text(credential_display),
            "isSubtle": True,
            "spacing": "Small",
            "wrap": True,
        },
    ]

    for index, item in enumerate(taps, start=1):
        body.append(
            _account_container(
                item,
                index=index,
                credential_display=credential_display,
            )
        )

    body.extend(_footer_blocks())
    return _adaptive_card_envelope(body)


def build_tap_adaptive_card_copy_study_variants(
    credentials: tuple[EphemeralCredential, ...],
) -> dict[str, dict[str, Any]]:
    """Synthetic-only: three credential renderings for Teams copy UX evaluation."""

    return {
        "variant_a_codeblock_plaintext": build_tap_adaptive_card(
            credentials,
            credential_display=TapAdaptiveCardCredentialDisplay.CODE_BLOCK,
        ),
        "variant_b_input_text_readonly": build_tap_adaptive_card(
            credentials,
            credential_display=TapAdaptiveCardCredentialDisplay.INPUT_TEXT,
        ),
        "variant_c_textblock_monospace": build_tap_adaptive_card(
            credentials,
            credential_display=TapAdaptiveCardCredentialDisplay.TEXT_BLOCK,
        ),
    }


def account_container_ids(card: dict[str, Any]) -> tuple[str, ...]:
    """Stable container ids for tests (one per TAP account section)."""

    ids: list[str] = []
    for block in card.get("body", []):
        if not isinstance(block, dict):
            continue
        block_id = block.get("id")
        if (
            isinstance(block_id, str)
            and block_id.startswith(_ACCOUNT_CONTAINER_ID_PREFIX)
        ):
            ids.append(block_id)
    return tuple(ids)


def account_section_json(card: dict[str, Any], *, recipient_index: int) -> str:
    """Serialize one account container for pairing tests."""

    target = f"{_ACCOUNT_CONTAINER_ID_PREFIX}{recipient_index}"
    for block in card.get("body", []):
        if isinstance(block, dict) and block.get("id") == target:
            return json.dumps(block)
    raise AssertionError(f"Missing account container for recipient {recipient_index}")


def build_teams_graph_adaptive_message_body(
    card: dict[str, Any],
    *,
    attachment_id: str = TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
) -> dict[str, object]:
    if not attachment_id.strip():
        raise TapAdaptiveCardError("Adaptive Card attachment identifier is required.")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", attachment_id):
        raise TapAdaptiveCardError("Adaptive Card attachment identifier is invalid.")
    card_json = json.dumps(card, separators=(",", ":"), ensure_ascii=False)
    return {
        "body": {
            "contentType": "html",
            "content": f'<attachment id="{attachment_id}"></attachment>',
        },
        "attachments": [
            {
                "id": attachment_id,
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": card_json,
            }
        ],
    }


def validate_tap_card_graph_payload_size(body: dict[str, object]) -> None:
    serialized = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    size = len(serialized.encode("utf-8"))
    if size > MAX_TAP_CARD_GRAPH_PAYLOAD_BYTES:
        raise TapAdaptiveCardError(
            "Adaptive Card message exceeds the supported Teams size limit. "
            "Reduce the TAP bundle size before sending."
        )


def _adaptive_card_envelope(body: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "AdaptiveCard",
        "$schema": ADAPTIVE_CARD_SCHEMA,
        "version": ADAPTIVE_CARD_VERSION,
        "body": body,
    }


def _footer_blocks() -> list[dict[str, Any]]:
    return [
        {
            "type": "TextBlock",
            "text": "Confidential — do not forward or share outside the intended recipient.",
            "isSubtle": True,
            "wrap": True,
            "spacing": "Medium",
        },
        {
            "type": "TextBlock",
            "text": "Passes expire at the time shown. This chat message may be removed afterward.",
            "isSubtle": True,
            "wrap": True,
            "spacing": "None",
        },
    ]


def _account_container(
    item: EphemeralCredential,
    *,
    index: int,
    credential_display: TapAdaptiveCardCredentialDisplay,
) -> dict[str, Any]:
    display_name = _card_text(item.target_display_name or "—")
    upn = _card_text(item.target_upn or "—")
    tap: str | None = None
    if credential_display is not TapAdaptiveCardCredentialDisplay.EXTERNAL_NATIVE_CODEBLOCK:
        tap = _exact_tap_secret(item.secret_value)
    valid_from = (
        format_datetime_for_display(item.starts_at)
        if item.starts_at is not None
        else "—"
    )
    expiration = (
        format_datetime_for_display(item.expires_at)
        if item.expires_at is not None
        else "—"
    )
    one_time = _one_time_label(item.is_usable_once)

    items: list[dict[str, Any]] = [
        {
            "type": "TextBlock",
            "text": f"{index} · {display_name}",
            "weight": "Bolder",
            "wrap": True,
        },
        {
            "type": "ColumnSet",
            "spacing": "Small",
            "columns": [
                _column_block(f"Account\n{display_name}", width="stretch"),
            ],
        },
        {
            "type": "ColumnSet",
            "spacing": "None",
            "columns": [
                _column_block(f"UPN\n{upn}", width="stretch"),
            ],
        },
        {
            "type": "TextBlock",
            "text": "Temporary Access Pass",
            "weight": "Bolder",
            "spacing": "Small",
            "wrap": True,
        },
        *_credential_display_blocks(
            tap,
            index=index,
            credential_display=credential_display,
        ),
        {
            "type": "ColumnSet",
            "spacing": "Small",
            "separator": True,
            "columns": [
                _column_block(f"Valid from\n{valid_from}", width="stretch"),
                _column_block(f"Expires\n{expiration}", width="stretch"),
                _column_block(f"One-time\n{one_time}", width="auto"),
            ],
        },
    ]

    return {
        "type": "Container",
        "id": f"{_ACCOUNT_CONTAINER_ID_PREFIX}{index}",
        "style": "emphasis",
        "showBorder": True,
        "spacing": "Medium",
        "items": items,
    }


def _column_block(text: str, *, width: str) -> dict[str, Any]:
    return {
        "type": "Column",
        "width": width,
        "items": [
            {
                "type": "TextBlock",
                "text": text,
                "wrap": True,
                "isSubtle": True,
                "size": "Small",
            }
        ],
    }


def _credential_display_blocks(
    tap: str | None,
    *,
    index: int,
    credential_display: TapAdaptiveCardCredentialDisplay,
) -> list[dict[str, Any]]:
    if credential_display is TapAdaptiveCardCredentialDisplay.EXTERNAL_NATIVE_CODEBLOCK:
        return [
            {
                "type": "TextBlock",
                "text": _EXTERNAL_COPY_INSTRUCTION,
                "isSubtle": True,
                "spacing": "Small",
                "wrap": True,
                "size": "Small",
            },
        ]
    if tap is None:
        raise TapAdaptiveCardError("Credential value is required for this card display mode.")
    if credential_display is TapAdaptiveCardCredentialDisplay.CODE_BLOCK:
        return [
            {
                "type": "CodeBlock",
                "codeSnippet": tap,
                "language": "PlainText",
            }
        ]
    if credential_display is TapAdaptiveCardCredentialDisplay.INPUT_TEXT:
        # Copy-study only: Input.Text is editable in Teams and has no read-only property in schema 1.5.
        return [
            {
                "type": "Input.Text",
                "id": f"tapValue{index}",
                "value": tap,
                "spacing": "Small",
            },
            {
                "type": "TextBlock",
                "text": (
                    "Copy-study variant: prefilled input (may look editable; "
                    "not used for production sends)."
                ),
                "isSubtle": True,
                "spacing": "None",
                "wrap": True,
                "size": "Small",
            },
        ]
    return [
        _credential_value_container(tap),
        {
            "type": "TextBlock",
            "text": "Select the pass text to copy.",
            "isSubtle": True,
            "spacing": "None",
            "wrap": True,
            "size": "Small",
        },
    ]


def _card_header_blocks() -> list[dict[str, Any]]:
    return [
        {
            "type": "TextBlock",
            "text": _CARD_TITLE_TEXT,
            "weight": "Bolder",
            "size": "Large",
            "wrap": True,
        },
        {
            "type": "TextBlock",
            "text": "Temporary Access Pass",
            "isSubtle": True,
            "spacing": "None",
            "wrap": True,
        },
    ]


def _card_intro_text(
    credential_display: TapAdaptiveCardCredentialDisplay,
) -> str:
    if credential_display is TapAdaptiveCardCredentialDisplay.EXTERNAL_NATIVE_CODEBLOCK:
        return "Each section below belongs to one account."
    return (
        "Each section below belongs to one account. Copy only the pass "
        "shown in that account's box."
    )


def _credential_value_container(tap: str) -> dict[str, Any]:
    """Monospace TAP inside a bordered emphasis box (non-input, schema-valid)."""

    return {
        "type": "Container",
        "style": "emphasis",
        "showBorder": True,
        "spacing": "Small",
        "items": [
            {
                "type": "TextBlock",
                "text": tap,
                "fontType": "Monospace",
                "weight": "Bolder",
                "color": "Accent",
                "wrap": True,
            }
        ],
    }


def _one_time_label(value: bool | None) -> str:
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    return "—"


def _exact_tap_secret(value: str) -> str:
    if not value:
        raise TapAdaptiveCardError("Each TAP must include a non-empty credential value.")
    if value != value.strip():
        raise TapAdaptiveCardError(
            "Temporary Access Pass values with leading or trailing whitespace "
            "cannot be shared in an Adaptive Card."
        )
    return value


def _card_text(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    return cleaned or "—"
