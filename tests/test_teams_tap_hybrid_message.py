"""Hybrid Adaptive Card + native Graph HTML codeblock TAP messages."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.tap_card import (
    TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
    TapAdaptiveCardCredentialDisplay,
    build_tap_adaptive_card,
    is_synthetic_tap_hybrid_two_account_test_bundle,
    synthetic_tap_card_test_credentials,
    synthetic_tap_card_two_account_test_credentials,
)
from mono365.teams.tap_graph_message import count_native_codeblocks
from mono365.teams.tap_hybrid_message import (
    HybridCodeblockPlacement,
    TapHybridMessageError,
    adaptive_card_excludes_tap_secrets,
    build_synthetic_tap_hybrid_graph_message_body,
    build_tap_hybrid_graph_message_body,
)
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
from mono365.teams.tap_sharing import (
    send_synthetic_tap_hybrid_card_copy_test_message,
    send_synthetic_tap_hybrid_two_account_test_message,
    send_tap_share_message,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
REAL_TAP = "Ab12Cd34Ef56Gh78"
SYNTH = "SYNTH-CARD-TEST-0001"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def authorize_tap_sharing(monkeypatch):
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)


def _tap(
    *,
    secret: str = REAL_TAP,
    upn: str = "user@contoso.com",
    name: str = "User",
) -> EphemeralCredential:
    return EphemeralCredential(
        operation_id=str(uuid4()),
        target_object_id=str(uuid4()),
        target_upn=upn,
        target_display_name=name,
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=secret,
        expires_at=datetime(2099, 6, 1, tzinfo=timezone.utc),
        is_usable_once=True,
    )


def test_hybrid_synthetic_card_excludes_secret() -> None:
    bundle = synthetic_tap_card_test_credentials()
    body = build_synthetic_tap_hybrid_graph_message_body()
    card = json.loads(str(body["attachments"][0]["content"]))
    assert adaptive_card_excludes_tap_secrets(card, bundle)
    assert SYNTH not in json.dumps(card)
    assert count_native_codeblocks(str(body["body"]["content"])) == 1
    assert SYNTH in str(body["body"]["content"])
    assert json.dumps(body).count(SYNTH) == 1


def test_hybrid_card_uses_external_credential_display() -> None:
    bundle = synthetic_tap_card_test_credentials()
    body = build_tap_hybrid_graph_message_body(bundle)
    card = json.loads(str(body["attachments"][0]["content"]))
    card_text = json.dumps(card)
    assert card["body"][0]["text"] == "🔐 Mono365"
    assert card["body"][1]["text"] == "Temporary Access Pass"
    assert "Account\\n" in card_text or "Account\n" in card_text
    assert (
        "Copy the Temporary Access Pass from the code block immediately below this card."
        in card_text
    )
    assert "····" not in card_text
    assert "Shown below with Copy" not in card_text


def test_hybrid_placement_after_attachment_default() -> None:
    body = build_synthetic_tap_hybrid_graph_message_body()
    content = str(body["body"]["content"])
    attachment_idx = content.index(f'<attachment id="{TAP_ADAPTIVE_CARD_ATTACHMENT_ID}">')
    code_idx = content.index("<codeblock")
    assert attachment_idx < code_idx


def test_hybrid_placement_before_attachment() -> None:
    body = build_synthetic_tap_hybrid_graph_message_body(
        placement=HybridCodeblockPlacement.BEFORE_ATTACHMENT,
    )
    content = str(body["body"]["content"])
    code_idx = content.index("<codeblock")
    attachment_idx = content.index(f'<attachment id="{TAP_ADAPTIVE_CARD_ATTACHMENT_ID}">')
    assert code_idx < attachment_idx


def test_hybrid_multi_tap_pairing() -> None:
    bundle = (
        _tap(secret="TAP-ONE", name="Adele Vance", upn="a@contoso.com"),
        _tap(secret="TAP-TWO", name="Alex Wilber", upn="b@contoso.com"),
    )
    body = build_tap_hybrid_graph_message_body(bundle)
    content = str(body["body"]["content"])
    card = json.loads(str(body["attachments"][0]["content"]))
    assert adaptive_card_excludes_tap_secrets(card, bundle)
    assert count_native_codeblocks(content) == 2
    assert json.dumps(body).count("TAP-ONE") == 1
    assert json.dumps(body).count("TAP-TWO") == 1
    assert "1 · Adele Vance" in content
    assert "2 · Alex Wilber" in content


def test_production_adaptive_card_still_embeds_credential() -> None:
    card = build_tap_adaptive_card((_tap(secret=REAL_TAP),))
    assert REAL_TAP in json.dumps(card)


def test_external_shell_card_alone_has_no_secret() -> None:
    bundle = (_tap(secret=REAL_TAP),)
    card = build_tap_adaptive_card(
        bundle,
        credential_display=TapAdaptiveCardCredentialDisplay.EXTERNAL_NATIVE_CODEBLOCK,
    )
    assert adaptive_card_excludes_tap_secrets(card, bundle)


def test_hybrid_whitespace_tap_rejected() -> None:
    with pytest.raises(TapHybridMessageError, match="whitespace"):
        build_tap_hybrid_graph_message_body((_tap(secret="  x  "),))


def test_send_synthetic_hybrid_test_posts_combined_body() -> None:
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
        return _FakeResponse(201, {"id": "1700000000200"}, headers={"request-id": "req-hy"})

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
        "Op",
        "op@contoso.com",
        "home",
        frozenset({GraphCapability.TEAMS_CHAT_MESSAGE_SEND}),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Op",
            user_principal_name="op@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )
    result = send_synthetic_tap_hybrid_card_copy_test_message(
        client,
        destination,
        session,
    )
    assert result.graph_result.http_status == 201
    assert len(posts) == 1
    payload = posts[0]
    assert "attachments" in payload
    assert SYNTH in str(payload["body"]["content"])
    assert SYNTH not in str(payload["attachments"][0]["content"])
    assert REAL_TAP not in json.dumps(payload)


def test_production_hybrid_format_send_with_authorization() -> None:
    from tests.test_teams_tap_share_backend_acceptance import (
        _FakeResponse,
        _PreflightThenPostHttp,
        _coworker_preflight,
        _destination,
        _graph_client,
        _session,
    )

    posts: list[dict] = []

    def post_handler(url: str, kwargs):
        posts.append(kwargs.get("json") or {})
        return _FakeResponse(201, {"id": "1700000000300"}, headers={"request-id": "req-hy-prod"})

    http = _PreflightThenPostHttp(preflight=_coworker_preflight(), post_handler=post_handler)
    client = _graph_client(http)
    result = send_tap_share_message(
        client,
        _destination(),
        _session(),
        (_tap(),),
        presentation_format=TapTeamsPresentationFormat.HYBRID_ADAPTIVE_CARD_COPY,
    )
    assert result.tap_count == 1
    payload = posts[0]
    assert REAL_TAP in str(payload["body"]["content"])
    assert REAL_TAP not in str(payload["attachments"][0]["content"])
    assert json.dumps(payload).count(REAL_TAP) == 1


def test_synthetic_two_account_hybrid_bundle_guard() -> None:
    bundle = synthetic_tap_card_two_account_test_credentials()
    assert is_synthetic_tap_hybrid_two_account_test_bundle(bundle)
    body = build_tap_hybrid_graph_message_body(bundle)
    content = str(body["body"]["content"])
    assert count_native_codeblocks(content) == 2
    assert json.dumps(body).count("SYNTH-CARD-TEST-0001") == 1
    assert json.dumps(body).count("SYNTH-CARD-TEST-0002") == 1
    card = json.loads(str(body["attachments"][0]["content"]))
    card_text = json.dumps(card)
    assert "SYNTH-CARD-TEST-0001" not in card_text
    assert "SYNTH-CARD-TEST-0002" not in card_text
    assert "1 · Synthetic Card Test User A" in content
    assert "2 · Synthetic Card Test User B" in content


def test_send_synthetic_hybrid_two_account_test_message() -> None:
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
        return _FakeResponse(201, {"id": "1700000000301"}, headers={"request-id": "req-hy-2"})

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
        "Op",
        "op@contoso.com",
        "home",
        frozenset({GraphCapability.TEAMS_CHAT_MESSAGE_SEND}),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Op",
            user_principal_name="op@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )
    result = send_synthetic_tap_hybrid_two_account_test_message(
        client,
        destination,
        session,
    )
    assert result.graph_result.http_status == 201
    payload = posts[0]
    assert count_native_codeblocks(str(payload["body"]["content"])) == 2
    assert json.dumps(payload).count("SYNTH-CARD-TEST-0001") == 1
    assert json.dumps(payload).count("SYNTH-CARD-TEST-0002") == 1
