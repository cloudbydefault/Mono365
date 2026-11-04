"""Native Graph HTML TAP messages with Teams codeblock Copy UX."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.integration import TeamsDestinationSessionError
from mono365.teams.tap_card import is_synthetic_tap_card_test_bundle, synthetic_tap_card_test_credentials
from mono365.teams.tap_graph_message import (
    TapGraphHtmlMessageError,
    build_tap_graph_html_message_body,
    count_native_codeblocks,
)
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
from mono365.teams.tap_sharing import (
    send_synthetic_tap_native_graph_message_test_message,
    send_tap_share_message,
)

_CODEBLOCK_OPEN = '<codeblock class="plaintext"><code>'

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
REAL_TAP = "Ab12Cd34Ef56Gh78"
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
    expires: datetime | None = None,
) -> EphemeralCredential:
    return EphemeralCredential(
        operation_id=str(uuid4()),
        target_object_id=str(uuid4()),
        target_upn=upn,
        target_display_name=name,
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=secret,
        expires_at=expires or datetime(2099, 6, 1, tzinfo=timezone.utc),
        is_usable_once=True,
    )


def test_native_graph_message_header_and_single_codeblock() -> None:
    body = build_tap_graph_html_message_body(synthetic_tap_card_test_credentials())
    content = str(body["body"]["content"])
    assert "<strong>Mono365</strong>" in content
    assert "Temporary Access Pass" in content
    assert count_native_codeblocks(content) == 1
    assert "<codeblock" not in content.split(_CODEBLOCK_MARKER(content), 1)[0]


def _CODEBLOCK_MARKER(content: str) -> str:
    idx = content.find('<codeblock class="plaintext">')
    return content[:idx] if idx >= 0 else content


def test_native_graph_message_no_accidental_codeblock_in_prose() -> None:
    body = build_tap_graph_html_message_body(synthetic_tap_card_test_credentials())
    content = str(body["body"]["content"])
    prose, _rest = content.split('<codeblock class="plaintext">', 1)
    assert "codeblock" not in prose.casefold().replace("temporary access pass", "")


def test_presentation_format_combo_indices() -> None:
    assert TapTeamsPresentationFormat.from_combo_index(0) is TapTeamsPresentationFormat.STANDARD_MESSAGE
    assert TapTeamsPresentationFormat.from_combo_index(1) is TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD
    assert TapTeamsPresentationFormat.from_combo_index(2) is TapTeamsPresentationFormat.NATIVE_GRAPH_HTML
    assert TapTeamsPresentationFormat.from_combo_index(3) is TapTeamsPresentationFormat.HYBRID_ADAPTIVE_CARD_COPY
    assert (
        TapTeamsPresentationFormat.HYBRID_ADAPTIVE_CARD_COPY.confirmation_label()
        == "Hybrid card + native Copy (Adaptive Card + code block)"
    )


def test_native_graph_synthetic_bundle_layout_fields() -> None:
    body = build_tap_graph_html_message_body(synthetic_tap_card_test_credentials())
    content = str(body["body"]["content"])
    assert "Synthetic Card Test User" in content
    assert "synthetic.card.test@example.test" in content
    assert "SYNTH-CARD-TEST-0001" in content
    assert "Confidential credential — do not forward." in content
    assert "This message may be removed after TAP expiration." in content
    assert "<strong>Credential</strong>" in content
    assert "<strong>1 ·" in content
    assert "Valid from" in content
    assert "Expiration" in content
    assert "One-time use" in content
    assert content.count("Temporary Access Pass") == 1


def test_native_graph_multi_tap_pairing() -> None:
    bundle = (
        _tap(secret="TAP-AAA", upn="a@contoso.com", name="Adele Vance"),
        _tap(secret="TAP-BBB", upn="b@contoso.com", name="Alex Wilber"),
    )
    body = build_tap_graph_html_message_body(bundle)
    content = str(body["body"]["content"])
    assert count_native_codeblocks(content) == 2
    parts = content.split(_CODEBLOCK_OPEN)
    assert len(parts) == 3
    assert "TAP-AAA" in parts[1]
    assert "TAP-BBB" in parts[2]
    assert "Adele Vance" in content
    assert "Alex Wilber" in content
    assert "a@contoso.com" in content
    assert "b@contoso.com" in content
    assert "<strong>1 ·" in content
    assert "<strong>2 ·" in content


def test_native_graph_html_escapes_account_markup() -> None:
    body = build_tap_graph_html_message_body(
        (_tap(name='O"Reilly <script>', upn="weird@contoso.com", secret="PLAIN-99"),)
    )
    content = str(body["body"]["content"])
    assert "<script>" not in content
    assert "PLAIN-99" in content
    json.loads(json.dumps(body))


def test_native_graph_whitespace_tap_rejected() -> None:
    with pytest.raises(TapGraphHtmlMessageError, match="whitespace"):
        build_tap_graph_html_message_body((_tap(secret="  TAP  "),))


def test_synthetic_native_test_rejects_non_synthetic_bundle(monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.teams.tap_sharing.synthetic_tap_card_test_credentials",
        lambda: (_tap(secret=REAL_TAP),),
    )
    from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
    from tests.test_teams_tap_share_backend_acceptance import (
        _FakeResponse,
        _PreflightThenPostHttp,
        _coworker_preflight,
        _graph_client,
    )

    def post_handler(url: str, kwargs):
        return _FakeResponse(201, {"id": "1"}, headers={})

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
    with pytest.raises(TeamsDestinationSessionError, match="misconfigured"):
        send_synthetic_tap_native_graph_message_test_message(
            client,
            destination,
            session,
        )


def test_graph_native_format_send_posts_html_codeblock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        return _FakeResponse(201, {"id": "1700000000100"}, headers={"request-id": "req-ng"})

    http = _PreflightThenPostHttp(preflight=_coworker_preflight(), post_handler=post_handler)
    client = _graph_client(http)
    result = send_tap_share_message(
        client,
        _destination(),
        _session(),
        (_tap(),),
        presentation_format=TapTeamsPresentationFormat.NATIVE_GRAPH_HTML,
    )
    assert result.tap_count == 1
    assert len(posts) == 1
    content = str(posts[0]["body"]["content"])
    assert count_native_codeblocks(content) == 1
    assert REAL_TAP in content
    assert "attachments" not in posts[0]


def test_native_graph_build_not_logged(caplog) -> None:
    secret = "SECRET-NATIVE-LOG-TEST"
    with caplog.at_level(logging.DEBUG):
        build_tap_graph_html_message_body((_tap(secret=secret),))
    assert secret not in "\n".join(caplog.messages)


def test_synthetic_bundle_guard() -> None:
    assert is_synthetic_tap_card_test_bundle(synthetic_tap_card_test_credentials())
