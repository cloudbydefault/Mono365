"""Graph HTML codeblock synthetic copy UX experiment."""

from __future__ import annotations

import json
import os

import pytest

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.tap_card import build_tap_adaptive_card, synthetic_tap_card_test_credentials
from mono365.teams.tap_graph_codeblock import (
    TapGraphCodeblockError,
    build_graph_codeblock_plus_adaptive_card_experiment_body,
    build_synthetic_tap_graph_codeblock_message_body,
    combined_message_duplicates_credential,
    require_synthetic_graph_codeblock_secret,
    synthetic_graph_codeblock_test_secret,
)
from mono365.teams.tap_graph_message import count_native_codeblocks
from mono365.teams.tap_sharing import send_synthetic_tap_graph_codeblock_test_message

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
REAL_TAP = "Ab12Cd34Ef56Gh78"
SYNTH = "SYNTH-CARD-TEST-0001"


def test_synthetic_secret_helper_matches_card_test_bundle() -> None:
    assert synthetic_graph_codeblock_test_secret() == SYNTH


def test_graph_codeblock_body_uses_plaintext_codeblock() -> None:
    body = build_synthetic_tap_graph_codeblock_message_body(SYNTH)
    assert body["body"]["contentType"] == "html"
    content = str(body["body"]["content"])
    assert count_native_codeblocks(content) == 1
    assert f"<code>{SYNTH}</code>" in content
    assert "attachments" not in body
    assert "<strong>Mono365</strong>" in content
    prose = content.split('<codeblock class="plaintext">', 1)[0]
    assert "codeblock" not in prose.casefold().replace("temporary access pass", "")


def test_graph_codeblock_rejects_real_tap() -> None:
    with pytest.raises(TapGraphCodeblockError, match="SYNTH-CARD-TEST"):
        require_synthetic_graph_codeblock_secret(REAL_TAP)
    with pytest.raises(TapGraphCodeblockError, match="SYNTH-CARD-TEST"):
        build_synthetic_tap_graph_codeblock_message_body(REAL_TAP)


def test_graph_codeblock_html_escapes_markup_in_code_value() -> None:
    secret = "SYNTH-CARD-TEST-<not-html>"
    credential = EphemeralCredential(
        operation_id="op",
        target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        target_upn="synthetic.card.test@example.test",
        target_display_name="Synthetic",
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=secret,
        expires_at=None,
        is_usable_once=True,
    )
    from mono365.teams.tap_graph_message import build_tap_graph_html_message_body

    body = build_tap_graph_html_message_body((credential,))
    content = str(body["body"]["content"])
    assert "<not-html>" not in content
    assert "&lt;not-html&gt;" in content


def test_combined_codeblock_and_adaptive_card_duplicates_credential() -> None:
    card = build_tap_adaptive_card(synthetic_tap_card_test_credentials())
    assert combined_message_duplicates_credential(synthetic_secret=SYNTH, card=card)
    combined = build_graph_codeblock_plus_adaptive_card_experiment_body(SYNTH, card)
    serialized = json.dumps(combined)
    assert serialized.count(SYNTH) >= 2
    assert "attachments" in combined
    assert "<codeblock" in str(combined["body"]["content"])


def test_send_synthetic_graph_codeblock_rejects_real_credential_in_builder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mono365.teams import tap_graph_codeblock as module

    monkeypatch.setattr(
        module,
        "synthetic_graph_codeblock_test_secret",
        lambda: REAL_TAP,
    )
    with pytest.raises(TapGraphCodeblockError):
        build_synthetic_tap_graph_codeblock_message_body(REAL_TAP)


def test_send_synthetic_graph_codeblock_test_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import datetime, timezone

    from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
    from tests.test_teams_tap_share_backend_acceptance import (
        _FakeResponse,
        _PreflightThenPostHttp,
        _coworker_preflight,
        _graph_client,
    )

    posts: list[dict] = []

    def post_handler(url: str, kwargs):
        posts.append(kwargs.get("json") or {})
        return _FakeResponse(201, {"id": "1700000000099"}, headers={"request-id": "req-cb"})

    http = _PreflightThenPostHttp(preflight=_coworker_preflight(), post_handler=post_handler)
    client = _graph_client(http)
    destination = TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        label="1:1",
        verification_summary="verified",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="peer@contoso.com",
    )
    session = GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.TEAMS_CHAT_MESSAGE_SEND}),
        datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc),
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )
    result = send_synthetic_tap_graph_codeblock_test_message(
        client,
        destination,
        session,
    )
    assert result.tap_count == 0
    assert result.graph_result.http_status == 201
    assert len(posts) == 1
    content = str(posts[0]["body"]["content"])
    assert "<codeblock" in content
    assert SYNTH in content
    assert REAL_TAP not in content


def test_production_send_path_unchanged_still_uses_adaptive_card_only() -> None:
    """Graph codeblock experiment must not alter production adaptive card builder."""

    real = EphemeralCredential(
        operation_id="op",
        target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        target_upn="user@contoso.com",
        target_display_name="User",
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=REAL_TAP,
        expires_at=None,
        is_usable_once=True,
    )
    with pytest.raises(Exception):
        build_synthetic_tap_graph_codeblock_message_body(REAL_TAP)
    card_body = build_tap_adaptive_card((real,))
    assert REAL_TAP in json.dumps(card_body)
