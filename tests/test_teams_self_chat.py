"""Teams self-chat verification logic."""

from __future__ import annotations

from mono365.teams.self_chat import (
    MemberVerificationStatus,
    SelfChatDiscoveryStatus,
    is_one_on_one_chat,
    member_entra_user_id,
    select_verified_self_chat,
    verify_self_chat_members,
)


def test_one_on_one_chat_type() -> None:
    assert is_one_on_one_chat({"chatType": "oneOnOne"})
    assert not is_one_on_one_chat({"chatType": "group"})


def test_member_entra_user_id_ignores_opaque_membership_id() -> None:
    assert (
        member_entra_user_id(
            {"id": "opaque-membership-id", "userId": "operator-id"}
        )
        == "operator-id"
    )
    assert member_entra_user_id({"id": "opaque-membership-id"}) is None


def test_verify_self_chat_members_accepts_operator_user_id() -> None:
    result = verify_self_chat_members(
        ({"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},),
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )
    assert result.status is MemberVerificationStatus.VERIFIED


def test_verify_self_chat_rejects_missing_user_id() -> None:
    result = verify_self_chat_members(
        ({"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},),
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )
    assert result.status is MemberVerificationStatus.REJECTED


def test_verify_self_chat_rejects_additional_participant() -> None:
    result = verify_self_chat_members(
        (
            {"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
            {"userId": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"},
        ),
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )
    assert result.status is MemberVerificationStatus.REJECTED


def test_verify_self_chat_rejects_empty_member_list() -> None:
    result = verify_self_chat_members(
        (),
        operator_object_id="operator-id",
    )
    assert result.status is MemberVerificationStatus.INCOMPLETE


def test_select_self_chat_returns_destination() -> None:
    result = select_verified_self_chat(
        ("19:self-chat-id@thread.v2",),
        tenant_id="tenant-id",
        operator_object_id="operator-id",
        operator_upn="operator@contoso.com",
        chats_examined=3,
    )
    assert result.status is SelfChatDiscoveryStatus.FOUND
    assert result.destination is not None
    assert result.destination.chat_id == "19:self-chat-id@thread.v2"
    assert result.chats_examined == 3


def test_select_self_chat_reports_not_found() -> None:
    result = select_verified_self_chat(
        (),
        tenant_id="tenant-id",
        operator_object_id="operator-id",
        operator_upn="operator@contoso.com",
        chats_examined=0,
    )
    assert result.status is SelfChatDiscoveryStatus.NOT_FOUND
    assert result.destination is None
