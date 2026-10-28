"""Teams self-chat verification logic."""

from __future__ import annotations

from mono365.teams.self_chat import (
    SelfChatDiscoveryStatus,
    is_verified_operator_self_chat,
    select_verified_self_chat,
)


def test_self_chat_requires_one_on_one_type() -> None:
    chat = {
        "id": "chat-1",
        "chatType": "group",
        "members": [{"id": "operator-id"}],
    }
    assert not is_verified_operator_self_chat(chat, operator_object_id="operator-id")


def test_self_chat_accepts_single_operator_member() -> None:
    chat = {
        "id": "chat-self",
        "chatType": "oneOnOne",
        "members": [{"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}],
    }
    assert is_verified_operator_self_chat(
        chat,
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )


def test_self_chat_rejects_other_participant() -> None:
    chat = {
        "id": "chat-peer",
        "chatType": "oneOnOne",
        "members": [
            {"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
            {"id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"},
        ],
    }
    assert not is_verified_operator_self_chat(
        chat,
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )


def test_select_self_chat_returns_destination() -> None:
    result = select_verified_self_chat(
        (
            {
                "id": "19:self-chat-id@thread.v2",
                "chatType": "oneOnOne",
                "members": [{"userId": "operator-id"}],
            },
        ),
        tenant_id="tenant-id",
        operator_object_id="operator-id",
        operator_upn="operator@contoso.com",
    )
    assert result.status is SelfChatDiscoveryStatus.FOUND
    assert result.destination is not None
    assert result.destination.chat_id == "19:self-chat-id@thread.v2"
    assert result.destination.tenant_id == "tenant-id"


def test_select_self_chat_reports_not_found() -> None:
    result = select_verified_self_chat(
        (),
        tenant_id="tenant-id",
        operator_object_id="operator-id",
        operator_upn="operator@contoso.com",
    )
    assert result.status is SelfChatDiscoveryStatus.NOT_FOUND
    assert result.destination is None
