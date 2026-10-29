"""Teams self-chat and membership verification logic."""

from __future__ import annotations

from mono365.teams.discovery import (
    TeamsDestinationDiscoveryStatus,
    TeamsDiscoveryDiagnostic,
)
from mono365.teams.membership import (
    MemberVerificationStatus,
    is_one_on_one_chat,
    member_entra_user_id,
    verify_self_chat_members,
)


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


def test_one_on_one_chat_type() -> None:
    assert is_one_on_one_chat({"chatType": "oneOnOne"})
    assert not is_one_on_one_chat({"chatType": "group"})


def test_select_self_chat_not_found_diagnostic() -> None:
    from mono365.teams.discovery import _finalize_self_chat_discovery

    result = _finalize_self_chat_discovery(
        verified_ids=[],
        chats=(),
        listing_complete=True,
        examined=0,
        one_on_one_candidates=0,
        saw_incomplete_membership=False,
        pagination_limit_reached=False,
        tenant_id="tenant-id",
        operator_object_id="operator-id",
        operator_upn="operator@contoso.com",
    )
    assert result.status is TeamsDestinationDiscoveryStatus.NOT_FOUND
    assert result.diagnostic is TeamsDiscoveryDiagnostic.NO_CHATS_RETURNED
