"""Checkpoint A orchestration for Teams self-chat test messaging."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.graph.errors import GraphRequestError
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination
from mono365.teams.messaging import (
    CHECKPOINT_A_TEST_MESSAGE,
    TeamsGraphClient,
    TeamsGraphMessageResult,
)
from mono365.teams.self_chat import (
    SelfChatDiscoveryResult,
    SelfChatDiscoveryStatus,
    parse_chat_page,
    select_verified_self_chat,
)


@dataclass(frozen=True, slots=True)
class TeamsCheckpointSendResult:
    destination: TeamsDestination
    graph_result: TeamsGraphMessageResult
    delivery_note: str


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
    while examined_pages < 5:
        page_payload = client.list_operator_chats_page(next_url=next_url)
        chats, next_url = parse_chat_page(page_payload)
        collected.extend(chats)
        examined_pages += 1
        if not next_url:
            break
    return select_verified_self_chat(
        collected,
        tenant_id=session.tenant_id,
        operator_object_id=operator_id,
        operator_upn=operator_upn,
    )


def send_checkpoint_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
) -> TeamsCheckpointSendResult:
    if destination.tenant_id.strip() == "":
        raise ValueError("Tenant-bound destination is required.")
    graph_result = client.send_chat_message(
        destination,
        content=CHECKPOINT_A_TEST_MESSAGE,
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
