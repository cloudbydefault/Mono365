"""Adaptive Card payload for Teams TAP sharing (Checkpoint D)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.teams.tap_message import format_datetime_for_display, shareable_tap_credentials

ADAPTIVE_CARD_SCHEMA = "http://adaptivecards.io/schemas/adaptive-card.json"
ADAPTIVE_CARD_VERSION = "1.2"
TAP_ADAPTIVE_CARD_ATTACHMENT_ID = "Mono365TapShareCard001"
MAX_TAP_SHARE_CARD_COUNT = 10
MAX_TAP_CARD_GRAPH_PAYLOAD_BYTES = 28_000

_SYNTHETIC_TAP_PREFIX = "SYNTH-CARD-TEST-"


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


def build_tap_adaptive_card(
    credentials: tuple[EphemeralCredential, ...],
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
        {
            "type": "TextBlock",
            "text": "🔐 Temporary Access Pass",
            "weight": "Bolder",
            "size": "Large",
            "wrap": True,
        },
        {
            "type": "TextBlock",
            "text": "MONO365 · SECURE ONBOARDING",
            "isSubtle": True,
            "spacing": "None",
            "wrap": True,
        },
        {"type": "TextBlock", "text": " ", "separator": True, "spacing": "Medium"},
    ]

    for index, item in enumerate(taps, start=1):
        if index > 1:
            body.append(
                {
                    "type": "TextBlock",
                    "text": " ",
                    "separator": True,
                    "spacing": "Large",
                }
            )
        body.extend(_credential_card_blocks(item, index=index))

    body.extend(
        [
            {"type": "TextBlock", "text": " ", "separator": True, "spacing": "Large"},
            {
                "type": "TextBlock",
                "text": "Confidential credential — do not forward.",
                "isSubtle": True,
                "wrap": True,
                "spacing": "Small",
            },
            {
                "type": "TextBlock",
                "text": "This message may be removed after TAP expiration.",
                "isSubtle": True,
                "wrap": True,
                "spacing": "None",
            },
        ]
    )

    return {
        "type": "AdaptiveCard",
        "$schema": ADAPTIVE_CARD_SCHEMA,
        "version": ADAPTIVE_CARD_VERSION,
        "body": body,
    }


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


def _credential_card_blocks(
    item: EphemeralCredential,
    *,
    index: int,
) -> list[dict[str, Any]]:
    display_name = _card_text(item.target_display_name or "—")
    upn = _card_text(item.target_upn or "—")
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
    one_time = (
        "Yes"
        if item.is_usable_once
        else "No"
        if item.is_usable_once is not None
        else "—"
    )
    heading = f"{index} · {display_name}"
    return [
        {
            "type": "TextBlock",
            "text": heading,
            "weight": "Bolder",
            "wrap": True,
        },
        {
            "type": "FactSet",
            "facts": [
                {"title": "Account", "value": display_name},
                {"title": "UPN", "value": upn},
            ],
        },
        {
            "type": "TextBlock",
            "text": "Credential",
            "weight": "Bolder",
            "spacing": "Medium",
        },
        {
            "type": "TextBlock",
            "text": tap,
            "fontType": "Monospace",
            "weight": "Bolder",
            "color": "Accent",
            "wrap": True,
            "spacing": "Small",
        },
        {
            "type": "FactSet",
            "spacing": "Medium",
            "facts": [
                {"title": "Valid from", "value": valid_from},
                {"title": "Expiration", "value": expiration},
                {"title": "Timezone", "value": "UTC (display)"},
                {"title": "One-time use", "value": one_time},
            ],
        },
    ]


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
