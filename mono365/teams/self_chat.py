"""Discover a verified Microsoft Teams self-chat for the signed-in operator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from mono365.teams.destination import TeamsDestination, TeamsDestinationKind


class SelfChatDiscoveryStatus(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNSUPPORTED = "unsupported"


class MemberVerificationStatus(str, Enum):
    VERIFIED = "verified"
    INCOMPLETE = "incomplete"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class SelfChatDiscoveryResult:
    status: SelfChatDiscoveryStatus
    destination: TeamsDestination | None
    detail: str
    chats_examined: int


@dataclass(frozen=True, slots=True)
class MemberVerificationResult:
    status: MemberVerificationStatus
    detail: str
    member_user_ids: frozenset[str]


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


def verify_self_chat_members(
    members: Sequence[Mapping[str, object]],
    *,
    operator_object_id: str,
) -> MemberVerificationResult:
    """Authoritative membership check using GET /chats/{id}/members payloads."""

    operator = _normalize_id(operator_object_id)
    if not operator:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Operator identity is unavailable.",
            member_user_ids=frozenset(),
        )
    if not members:
        return MemberVerificationResult(
            status=MemberVerificationStatus.INCOMPLETE,
            detail="Chat membership data is empty or incomplete.",
            member_user_ids=frozenset(),
        )
    user_ids: set[str] = set()
    for entry in members:
        if not isinstance(entry, Mapping):
            return MemberVerificationResult(
                status=MemberVerificationStatus.REJECTED,
                detail="Chat membership payload is malformed.",
                member_user_ids=frozenset(),
            )
        user_id = member_entra_user_id(entry)
        if user_id is None:
            return MemberVerificationResult(
                status=MemberVerificationStatus.REJECTED,
                detail=(
                    "A chat member is missing a userId; Mono365 cannot verify "
                    "membership using opaque membership identifiers."
                ),
                member_user_ids=frozenset(),
            )
        user_ids.add(user_id)
    if not user_ids:
        return MemberVerificationResult(
            status=MemberVerificationStatus.INCOMPLETE,
            detail="No resolvable member user IDs were returned.",
            member_user_ids=frozenset(),
        )
    if user_ids - {operator}:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Chat includes another participant or external member.",
            member_user_ids=frozenset(user_ids),
        )
    if operator not in user_ids:
        return MemberVerificationResult(
            status=MemberVerificationStatus.REJECTED,
            detail="Signed-in operator is not a verified chat member.",
            member_user_ids=frozenset(user_ids),
        )
    return MemberVerificationResult(
        status=MemberVerificationStatus.VERIFIED,
        detail="All members resolve to the signed-in operator.",
        member_user_ids=frozenset(user_ids),
    )


def is_one_on_one_chat(chat: Mapping[str, object]) -> bool:
    chat_type = str(chat.get("chatType") or "").casefold()
    return chat_type == "oneonone"


def select_verified_self_chat(
    verified_chat_ids: Sequence[str],
    *,
    tenant_id: str,
    operator_object_id: str,
    operator_upn: str,
    chats_examined: int,
) -> SelfChatDiscoveryResult:
    unique = [chat_id.strip() for chat_id in verified_chat_ids if chat_id.strip()]
    if not unique:
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.NOT_FOUND,
            destination=None,
            detail=(
                "No verified one-on-one self chat was returned by Microsoft Graph. "
                "Teams self-chat is not supported in this tenant or environment."
            ),
            chats_examined=chats_examined,
        )
    if len(unique) > 1:
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.UNSUPPORTED,
            destination=None,
            detail=(
                "Multiple candidate self chats were returned; Mono365 requires a "
                "single unambiguous destination."
            ),
            chats_examined=chats_examined,
        )
    chat_id = unique[0]
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id=chat_id,
        tenant_id=tenant_id,
        operator_object_id=operator_object_id,
        label="My Teams chat",
        verification_summary=(
            f"Verified one-on-one chat containing only {operator_upn or 'the operator'}."
        ),
    )
    return SelfChatDiscoveryResult(
        status=SelfChatDiscoveryStatus.FOUND,
        destination=destination,
        detail=destination.verification_summary,
        chats_examined=chats_examined,
    )


def parse_chat_page(payload: Mapping[str, object]) -> tuple[tuple[dict[str, Any], ...], str | None]:
    values = payload.get("value")
    if not isinstance(values, list):
        return (), None
    chats: list[dict[str, Any]] = []
    for item in values:
        if isinstance(item, dict):
            chats.append(item)
    next_link = payload.get("@odata.nextLink")
    if isinstance(next_link, str) and next_link.strip():
        return tuple(chats), next_link.strip()
    return tuple(chats), None


def parse_member_page(
    payload: Mapping[str, object],
) -> tuple[tuple[dict[str, Any], ...], str | None]:
    values = payload.get("value")
    if not isinstance(values, list):
        return (), None
    members: list[dict[str, Any]] = []
    for item in values:
        if isinstance(item, dict):
            members.append(item)
    next_link = payload.get("@odata.nextLink")
    if isinstance(next_link, str) and next_link.strip():
        return tuple(members), next_link.strip()
    return tuple(members), None
