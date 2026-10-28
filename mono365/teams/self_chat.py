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


@dataclass(frozen=True, slots=True)
class SelfChatDiscoveryResult:
    status: SelfChatDiscoveryStatus
    destination: TeamsDestination | None
    detail: str
    chats_examined: int


def _normalize_id(value: object) -> str:
    return str(value or "").strip().casefold()


def _member_object_id(member: Mapping[str, object]) -> str:
    for key in ("userId", "id"):
        raw = member.get(key)
        if raw:
            return _normalize_id(raw)
    additional = member.get("additionalData")
    if isinstance(additional, Mapping):
        for key in ("userId", "id"):
            raw = additional.get(key)
            if raw:
                return _normalize_id(raw)
    return ""


def chat_member_object_ids(chat: Mapping[str, object]) -> frozenset[str]:
    members = chat.get("members")
    if not isinstance(members, list):
        return frozenset()
    ids: set[str] = set()
    for entry in members:
        if isinstance(entry, Mapping):
            member_id = _member_object_id(entry)
            if member_id:
                ids.add(member_id)
    return frozenset(ids)


def is_verified_operator_self_chat(
    chat: Mapping[str, object],
    *,
    operator_object_id: str,
) -> bool:
    """Return True when the chat is a one-on-one self conversation for the operator."""

    chat_type = str(chat.get("chatType") or "").casefold()
    if chat_type != "oneonone":
        return False
    operator = _normalize_id(operator_object_id)
    if not operator:
        return False
    member_ids = chat_member_object_ids(chat)
    if not member_ids:
        return False
    if member_ids - {operator}:
        return False
    return operator in member_ids


def select_verified_self_chat(
    chats: Sequence[Mapping[str, object]],
    *,
    tenant_id: str,
    operator_object_id: str,
    operator_upn: str,
) -> SelfChatDiscoveryResult:
    examined = 0
    matches: list[Mapping[str, object]] = []
    for chat in chats:
        if not isinstance(chat, Mapping):
            continue
        examined += 1
        if is_verified_operator_self_chat(chat, operator_object_id=operator_object_id):
            matches.append(chat)
    if not matches:
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.NOT_FOUND,
            destination=None,
            detail=(
                "No verified one-on-one self chat was returned by Microsoft Graph. "
                "Teams self-chat is not supported in this tenant or environment."
            ),
            chats_examined=examined,
        )
    if len(matches) > 1:
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.UNSUPPORTED,
            destination=None,
            detail=(
                "Multiple candidate self chats were returned; Mono365 requires a "
                "single unambiguous destination."
            ),
            chats_examined=examined,
        )
    chat = matches[0]
    chat_id = str(chat.get("id") or "").strip()
    if not chat_id:
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.UNSUPPORTED,
            destination=None,
            detail="Graph returned a self chat without a chat identifier.",
            chats_examined=examined,
        )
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
        chats_examined=examined,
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
