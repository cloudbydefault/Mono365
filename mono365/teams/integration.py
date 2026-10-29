"""Checkpoint A orchestration for Teams self-chat test messaging."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.graph.errors import GraphErrorDetails, GraphRequestError
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination
from mono365.teams.messaging import MAX_TEAMS_CHAT_LIST_PAGES, TeamsGraphClient, TeamsGraphMessageResult
from mono365.teams.self_chat import (
    MemberVerificationStatus,
    SelfChatDiscoveryResult,
    SelfChatDiscoveryStatus,
    is_one_on_one_chat,
    parse_chat_page,
    select_verified_self_chat,
    verify_self_chat_members,
)


@dataclass(frozen=True, slots=True)
class TeamsCheckpointSendResult:
    destination: TeamsDestination
    graph_result: TeamsGraphMessageResult
    delivery_note: str


class TeamsDestinationSessionError(ValueError):
    """Destination is stale or does not match the active Graph session."""


def destination_matches_session(
    destination: TeamsDestination,
    session: GraphSession,
) -> None:
    if destination.tenant_id.strip().casefold() != session.tenant_id.strip().casefold():
        raise TeamsDestinationSessionError(
            "Verified Teams destination belongs to a different tenant than the "
            "active Graph session."
        )
    operator = session.operator
    if operator is None:
        raise TeamsDestinationSessionError(
            "Signed-in operator identity is unavailable for Teams delivery."
        )
    if (
        destination.operator_object_id.strip().casefold()
        != operator.object_id.strip().casefold()
    ):
        raise TeamsDestinationSessionError(
            "Verified Teams destination does not match the signed-in operator."
        )


def discover_operator_self_chat(
    client: TeamsGraphClient,
    session: GraphSession,
) -> SelfChatDiscoveryResult:
    operator = session.operator
    if operator is None:
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.UNSUPPORTED,
            destination=None,
            detail="Signed-in operator identity is unavailable.",
            chats_examined=0,
        )
    profile = client.get_me_profile()
    operator_id = str(profile.get("id") or operator.object_id or "").strip()
    operator_upn = str(
        profile.get("userPrincipalName") or operator.user_principal_name or ""
    ).strip()
    if operator_id.casefold() != operator.object_id.casefold():
        return SelfChatDiscoveryResult(
            status=SelfChatDiscoveryStatus.UNSUPPORTED,
            destination=None,
            detail="Operator identity from Graph does not match the signed-in session.",
            chats_examined=0,
        )
    collected: list[dict] = []
    next_url: str | None = None
    examined_pages = 0
    while examined_pages < MAX_TEAMS_CHAT_LIST_PAGES:
        page_payload = client.list_operator_chats_page(next_url=next_url)
        chats, next_url = parse_chat_page(page_payload)
        collected.extend(chats)
        examined_pages += 1
        if not next_url:
            break
    verified_ids: list[str] = []
    examined = 0
    for chat in collected:
        if not isinstance(chat, dict):
            continue
        examined += 1
        if not is_one_on_one_chat(chat):
            continue
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id:
            continue
        members = client.list_chat_members(chat_id)
        verification = verify_self_chat_members(
            members,
            operator_object_id=operator_id,
        )
        if verification.status is MemberVerificationStatus.VERIFIED:
            verified_ids.append(chat_id)
    return select_verified_self_chat(
        verified_ids,
        tenant_id=session.tenant_id,
        operator_object_id=operator_id,
        operator_upn=operator_upn,
        chats_examined=examined,
    )


def send_checkpoint_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> TeamsCheckpointSendResult:
    destination_matches_session(destination, session)
    profile = client.get_me_profile()
    operator = session.operator
    assert operator is not None
    operator_id = str(profile.get("id") or operator.object_id or "").strip()
    if operator_id.casefold() != operator.object_id.casefold():
        raise TeamsDestinationSessionError(
            "Operator identity from Graph does not match the signed-in session."
        )
    members = client.list_chat_members(destination.chat_id)
    verification = verify_self_chat_members(members, operator_object_id=operator_id)
    if verification.status is not MemberVerificationStatus.VERIFIED:
        raise TeamsDestinationSessionError(
            "Verified destination membership changed or is no longer authoritative. "
            f"{verification.detail}"
        )
    graph_result = client.send_checkpoint_test_message(destination)
    if graph_result.http_status != 201 or not graph_result.message_id:
        raise GraphRequestError(
            GraphErrorDetails(
                status=graph_result.http_status,
                code="delivery_uncertain",
                message="Teams test message delivery is uncertain.",
                request_id=graph_result.request_id,
                retries=0,
            )
        )
    return TeamsCheckpointSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Microsoft Graph accepted the message (HTTP 201). Delivery to Teams "
            "is not the same as the operator having read it."
        ),
    )


def graph_error_message(error: GraphRequestError) -> str:
    detail = error.details
    parts = [detail.message]
    if detail.status is not None:
        parts.append(f"HTTP {detail.status}")
    if detail.request_id:
        parts.append(f"request-id={detail.request_id}")
    return " · ".join(parts)
