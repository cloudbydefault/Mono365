"""Checkpoint D: Adaptive Card TAP sharing tests."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from urllib.parse import quote
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GRAPH_BASE_URL
from mono365.graph.errors import GraphPermissionError, GraphRequestError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.tap_card import (
    ADAPTIVE_CARD_VERSION,
    DEFAULT_TAP_CREDENTIAL_DISPLAY,
    MAX_TAP_CARD_GRAPH_PAYLOAD_BYTES,
    TAP_ADAPTIVE_CARD_ATTACHMENT_ID,
    TapAdaptiveCardCredentialDisplay,
    TapAdaptiveCardError,
    account_section_json,
    build_tap_adaptive_card,
    build_tap_adaptive_card_copy_study_variants,
    build_teams_graph_adaptive_message_body,
    is_synthetic_tap_card_test_bundle,
    synthetic_tap_card_test_credentials,
    validate_tap_card_graph_payload_size,
)
from mono365.teams.tap_cleanup_schedule import schedule_tap_message_cleanup
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
from mono365.teams.tap_sharing import (
    TeamsTapShareSendResult,
    send_synthetic_tap_adaptive_card_test_message,
    send_tap_share_message,
)
from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PEER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
CHAT_ID = "19:peer@thread.v2"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
REAL_TAP = "Ab12Cd34Ef56Gh78"


@pytest.fixture(autouse=True)
def authorize_tap_sharing(monkeypatch):
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.USERS_READ,
                GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
                GraphCapability.TEAMS_CHAT_READ_BASIC,
            }
        ),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _destination() -> TeamsDestination:
    from tests.test_teams_tap_share_backend_acceptance import _destination as backend_destination

    return backend_destination()


def _tap(
    *,
    secret: str = REAL_TAP,
    upn: str = "user@contoso.com",
    name: str = "User",
    expires: datetime | None = None,
    starts: datetime | None = None,
    once: bool | None = True,
) -> EphemeralCredential:
    return EphemeralCredential(
        operation_id=str(uuid4()),
        target_object_id=str(uuid4()),
        target_upn=upn,
        target_display_name=name,
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=secret,
        starts_at=starts,
        expires_at=expires or datetime(2099, 6, 1, tzinfo=timezone.utc),
        is_usable_once=once,
    )


def test_adaptive_card_schema_and_graph_attachment_body() -> None:
    card = build_tap_adaptive_card((_tap(),))
    assert card["type"] == "AdaptiveCard"
    assert card["version"] == ADAPTIVE_CARD_VERSION
    assert card["version"] == "1.5"
    assert "actions" not in card
    body = build_teams_graph_adaptive_message_body(card)
    assert body["body"]["contentType"] == "html"
    assert f'id="{TAP_ADAPTIVE_CARD_ATTACHMENT_ID}"' in str(body["body"]["content"])
    attachment = body["attachments"][0]
    assert attachment["id"] == TAP_ADAPTIVE_CARD_ATTACHMENT_ID
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    parsed = json.loads(attachment["content"])
    assert parsed["type"] == "AdaptiveCard"


def test_production_default_uses_bordered_monospace_textblock() -> None:
    assert DEFAULT_TAP_CREDENTIAL_DISPLAY is TapAdaptiveCardCredentialDisplay.TEXT_BLOCK
    card = build_tap_adaptive_card((_tap(),))
    serialized = json.dumps(card)
    assert "isReadOnly" not in serialized
    assert "Input.Text" not in serialized
    account = next(
        block
        for block in card["body"]
        if block.get("type") == "Container"
        and block.get("id") == "Mono365TapAccount1"
    )
    credential_boxes = [
        item
        for item in account["items"]
        if item.get("type") == "Container"
        and item.get("showBorder") is True
        and any(
            sub.get("type") == "TextBlock" and sub.get("text") == REAL_TAP
            for sub in item.get("items", [])
        )
    ]
    assert len(credential_boxes) == 1
    assert card["body"][0]["text"] == "🔐 Mono365"
    assert card["body"][1]["text"] == "Temporary Access Pass"


def test_copy_study_variants_use_distinct_credential_elements() -> None:
    bundle = (
        _tap(secret="TAP-AAA", upn="a@contoso.com", name="Adele Vance"),
        _tap(secret="TAP-BBB", upn="b@contoso.com", name="Alex Wilber"),
    )
    variants = build_tap_adaptive_card_copy_study_variants(bundle)
    assert set(variants) == {
        "variant_a_codeblock_plaintext",
        "variant_b_input_text_readonly",
        "variant_c_textblock_monospace",
    }

    def first_container(card: dict) -> dict:
        return next(
            block for block in card["body"] if block.get("type") == "Container"
        )

    code_items = first_container(variants["variant_a_codeblock_plaintext"])["items"]
    assert any(item.get("type") == "CodeBlock" for item in code_items)
    assert any(
        item.get("type") == "CodeBlock" and item.get("language") == "PlainText"
        for item in code_items
    )

    input_items = first_container(variants["variant_b_input_text_readonly"])["items"]
    input_field = next(item for item in input_items if item.get("type") == "Input.Text")
    assert input_field.get("value") == "TAP-AAA"
    assert "isReadOnly" not in json.dumps(input_field)

    text_items = first_container(variants["variant_c_textblock_monospace"])["items"]
    assert any(
        item.get("type") == "Container"
        and item.get("showBorder") is True
        and any(
            sub.get("text") == "TAP-AAA" for sub in item.get("items", [])
        )
        for item in text_items
    )
    for card in variants.values():
        assert "actions" not in card


def _recipient_section_json(card: dict, *, recipient_index: int) -> str:
    return account_section_json(card, recipient_index=recipient_index)


def test_tap_value_and_upn_preserved_in_card() -> None:
    secret = "X9Y8-Z7W6"
    upn = "adele@contoso.com"
    card = build_tap_adaptive_card((_tap(secret=secret, upn=upn, name="Adele"),))
    serialized = json.dumps(card)
    assert secret in serialized
    assert upn in serialized
    assert " " not in secret


def test_recipient_headings_numbered_with_middle_dot() -> None:
    card = build_tap_adaptive_card(
        (
            _tap(secret="TAP-AAA", upn="a@contoso.com", name="Adele Vance"),
            _tap(secret="TAP-BBB", upn="b@contoso.com", name="Alex Wilber"),
        )
    )
    headings = []
    for block in card["body"]:
        if block.get("type") != "Container":
            continue
        for item in block.get("items", []):
            text = item.get("text")
            if (
                item.get("type") == "TextBlock"
                and item.get("weight") == "Bolder"
                and isinstance(text, str)
                and " · " in text
            ):
                headings.append(text)
    assert headings == ["1 · Adele Vance", "2 · Alex Wilber"]


def test_upn_tap_pairing_within_each_card_section() -> None:
    bundle = (
        _tap(secret="TAP-AAA", upn="a@contoso.com", name="Adele Vance"),
        _tap(secret="TAP-BBB", upn="b@contoso.com", name="Alex Wilber"),
    )
    card = build_tap_adaptive_card(bundle)
    for index, item in enumerate(bundle, start=1):
        section = _recipient_section_json(card, recipient_index=index)
        assert item.target_upn in section
        assert item.secret_value in section
        for other_index, other in enumerate(bundle, start=1):
            if other_index != index:
                assert other.secret_value not in section


def test_tap_with_surrounding_whitespace_rejected() -> None:
    with pytest.raises(TapAdaptiveCardError, match="whitespace"):
        build_tap_adaptive_card((_tap(secret="  TAP-TRIM  "),))


def test_ten_taps_single_card_with_pairing() -> None:
    bundle = tuple(
        _tap(
            secret=f"TAP-{index:02d}-ABCDEF",
            upn=f"user{index}@contoso.com",
            name=f"User {index}",
            expires=NOW + timedelta(hours=index + 1),
        )
        for index in range(10)
    )
    card = build_tap_adaptive_card(bundle)
    payload = build_teams_graph_adaptive_message_body(card)
    validate_tap_card_graph_payload_size(payload)
    text = json.dumps(card)
    for index, item in enumerate(bundle):
        assert item.secret_value in text
        assert item.target_upn in text
        section = _recipient_section_json(card, recipient_index=index + 1)
        assert item.secret_value in section
        assert item.target_upn in section


def test_user_controlled_fields_escaped_in_card_json() -> None:
    card = build_tap_adaptive_card(
        (
            _tap(
                name='O"Reilly <script>',
                upn="weird\\user@contoso.com",
                secret="PLAIN-TAP-99",
            ),
        )
    )
    serialized = json.dumps(card)
    assert "PLAIN-TAP-99" in serialized
    assert "<script>" in serialized
    json.loads(serialized)


def test_payload_size_validation_fails_before_send(monkeypatch) -> None:
    huge = _tap(secret="X" * 20_000, name="Y" * 500)
    card = build_tap_adaptive_card((huge,))
    body = build_teams_graph_adaptive_message_body(card)
    monkeypatch.setattr(
        "mono365.teams.tap_card.MAX_TAP_CARD_GRAPH_PAYLOAD_BYTES",
        500,
    )
    with pytest.raises(TapAdaptiveCardError, match="size limit"):
        validate_tap_card_graph_payload_size(body)


def test_graph_post_url_and_adaptive_body(
    monkeypatch,
) -> None:
    from tests.test_teams_tap_share_backend_acceptance import (
        _FakeResponse,
        _PreflightThenPostHttp,
        _coworker_preflight,
        _graph_client,
    )

    posts: list[dict] = []

    def post_handler(url: str, kwargs):
        posts.append(kwargs.get("json") or {})
        return _FakeResponse(
            201,
            {"id": "1700000000001"},
            headers={"request-id": "req-card"},
        )

    http = _PreflightThenPostHttp(preflight=_coworker_preflight(), post_handler=post_handler)
    client = _graph_client(http)
    result = send_tap_share_message(
        client,
        _destination(),
        _session(),
        (_tap(),),
        presentation_format=TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD,
    )
    assert result.graph_result.message_id == "1700000000001"
    assert len(posts) == 1
    body = posts[0]
    assert body["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"
    expected_url = f"{GRAPH_BASE_URL}/chats/{quote(CHAT_ID, safe='')}/messages"
    assert any(call[0] == "POST" and call[1] == expected_url for call in http.calls)


def test_no_second_post_on_card_http_403(monkeypatch) -> None:
    from tests.test_teams_tap_share_backend_acceptance import (
        _FakeResponse,
        _PreflightThenPostHttp,
        _coworker_preflight,
        _graph_client,
    )

    def post_handler(url: str, kwargs):
        return _FakeResponse(403, {"error": {"code": "Forbidden", "message": "denied"}})

    http = _PreflightThenPostHttp(preflight=_coworker_preflight(), post_handler=post_handler)
    client = _graph_client(http)
    with pytest.raises(GraphPermissionError):
        send_tap_share_message(
            client,
            _destination(),
            _session(),
            (_tap(),),
            presentation_format=TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD,
        )
    post_calls = [call for call in http.calls if call[0] == "POST"]
    assert len(post_calls) == 1


def test_synthetic_card_test_does_not_require_real_transmission_opt_in(
    monkeypatch,
) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    from tests.test_teams_tap_share_backend_acceptance import (
        _FakeResponse,
        _PreflightThenPostHttp,
        _coworker_preflight,
        _graph_client,
    )

    def post_handler(url: str, kwargs):
        return _FakeResponse(201, {"id": "1700000000002"}, headers={"request-id": "req-synth"})

    http = _PreflightThenPostHttp(preflight=_coworker_preflight(), post_handler=post_handler)
    client = _graph_client(http)
    bundle = synthetic_tap_card_test_credentials()
    assert is_synthetic_tap_card_test_bundle(bundle)
    result = send_synthetic_tap_adaptive_card_test_message(
        client,
        _destination(),
        _session(),
    )
    assert result.tap_count == 0
    assert result.graph_result.http_status == 201


def test_cleanup_schedule_unchanged_for_adaptive_send_result(tmp_path) -> None:
    store = TapMessageCleanupStore(tmp_path / "cleanup.json")
    send_result = TeamsTapShareSendResult(
        destination=_destination(),
        graph_result=MagicMock(http_status=201, message_id="1700000000003", request_id="req"),
        delivery_note="ok",
        tap_count=1,
    )
    outcome = schedule_tap_message_cleanup(
        store=store,
        session=_session(),
        destination=_destination(),
        send_result=send_result,
        credentials=(_tap(),),
        now=NOW,
    )
    assert outcome.promised
    assert outcome.record is not None
    assert outcome.record.message_id == "1700000000003"


def test_share_dialog_defaults_to_standard_message(qapp) -> None:
    service = MagicMock()
    service.session = _session()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    assert dialog._format_selector.currentIndex() == 0
    assert (
        dialog._controller.presentation_format
        is TapTeamsPresentationFormat.STANDARD_MESSAGE
    )


def test_teams_integration_dialog_exposes_synthetic_card_test(qapp) -> None:
    from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog
    from mono365.ui.teams_integration_state import TeamsIntegrationController

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsIntegrationTestDialog(TeamsIntegrationController(service), _session())
    assert dialog._synthetic_card_test.text() == "Send synthetic Adaptive Card test…"
    assert (
        dialog._synthetic_codeblock_test.text()
        == "Send synthetic native TAP message test…"
    )
    assert not dialog._synthetic_card_test.isEnabled()
    dialog.close()


def test_adaptive_card_build_not_logged(caplog) -> None:
    secret = "SECRET-TAP-LOG-TEST"
    with caplog.at_level(logging.DEBUG):
        build_tap_adaptive_card((_tap(secret=secret),))
        build_teams_graph_adaptive_message_body(build_tap_adaptive_card((_tap(secret=secret),)))
    joined = "\n".join(caplog.messages)
    assert secret not in joined
