"""Authoritative Teams chat membership verification."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum


class MemberVerificationStatus(str, Enum):
    VERIFIED = "verified"
    INCOMPLETE = "incomplete"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class MemberVerificationResult:
    status: MemberVerificationStatus
    detail: str
    member_count: int


def _normalize_id(value: object) -> str:
    return str(value or "").strip().casefold()


def member_entra_user_id(member: Mapping[str, object]) -> str | None:
    """Return the Entra user object ID from a conversationMember (never the opaque membership id)."""

    raw = member.get("userId")
    if isinstance(raw, str) and raw.strip():
        return _normalize_id(raw)
    additional = member.get("additionalData")
    if isinstance(additional, Mapping):
        nested = additional.get("userId")
        if isinstance(nested, str) and nested.strip():
            return _normalize_id(nested)
    return None


def member_is_internal_participant(member: Mapping[str, object]) -> bool:
    odata_type = str(member.get("@odata.type") or "").casefold()
    if not odata_type:
        return True
    blocked = ("guest", "anonymous", "external")
    return not any(token in odata_type for token in blocked)


def _verify_members_base(
    members: Sequence[Mapping[str, object]],
    *,
    allowed_user_ids: frozenset[str],
    operator_object_id: str,
) -> MemberVerificationResult:
    operator = _normalize_id(operator_object_id)
    if not operator:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Operator identity is unavailable.",
            member_count=0,
        )
    if not members:
        return MemberVerificationResult(
            status=MemberVerificationStatus.INCOMPLETE,
            detail="Chat membership data is empty or incomplete.",
            member_count=0,
        )
    user_ids: set[str] = set()
    for entry in members:
        if not isinstance(entry, Mapping):
            return MemberVerificationResult(
                status=MemberVerificationStatus.REJECTED,
                detail="Chat membership payload is malformed.",
                member_count=len(members),
            )
        if not member_is_internal_participant(entry):
            return MemberVerificationResult(
                status=MemberVerificationStatus.REJECTED,
                detail="Chat includes a guest or external participant.",
                member_count=len(members),
            )
        user_id = member_entra_user_id(entry)
        if user_id is None:
            return MemberVerificationResult(
                status=MemberVerificationStatus.REJECTED,
                detail=(
                    "A chat member is missing a userId; membership cannot be "
                    "verified using opaque membership identifiers."
                ),
                member_count=len(members),
            )
        user_ids.add(user_id)
    if not user_ids:
        return MemberVerificationResult(
            status=MemberVerificationStatus.INCOMPLETE,
            detail="No resolvable member user IDs were returned.",
            member_count=len(members),
        )
    if operator not in user_ids:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Signed-in operator is not a verified chat member.",
            member_count=len(user_ids),
        )
    if user_ids != allowed_user_ids:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Chat membership does not match the required participants.",
            member_count=len(user_ids),
        )
    return MemberVerificationResult(
        status=MemberVerificationStatus.VERIFIED,
        detail="Membership verified for all required participants.",
        member_count=len(user_ids),
    )


def verify_self_chat_members(
    members: Sequence[Mapping[str, object]],
    *,
    operator_object_id: str,
) -> MemberVerificationResult:
    operator = _normalize_id(operator_object_id)
    return _verify_members_base(
        members,
        allowed_user_ids=frozenset({operator}) if operator else frozenset(),
        operator_object_id=operator_object_id,
    )


def verify_one_to_one_test_members(
    members: Sequence[Mapping[str, object]],
    *,
    operator_object_id: str,
    peer_object_id: str,
) -> MemberVerificationResult:
    operator = _normalize_id(operator_object_id)
    peer = _normalize_id(peer_object_id)
    if not peer or peer == operator:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Test user identity is invalid.",
            member_count=0,
        )
    return _verify_members_base(
        members,
        allowed_user_ids=frozenset({operator, peer}),
        operator_object_id=operator_object_id,
    )


def is_one_on_one_chat(chat: Mapping[str, object]) -> bool:
    chat_type = str(chat.get("chatType") or "").casefold()
    return chat_type == "oneonone"


def is_allowed_checkpoint_chat_type(chat: Mapping[str, object]) -> bool:
    chat_type = str(chat.get("chatType") or "").casefold()
    if chat_type in {"group", "meeting", "unknownfuturevalue"}:
        return False
    return chat_type == "oneonone"
