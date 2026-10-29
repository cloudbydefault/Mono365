"""Checkpoint A orchestration for Teams test messaging."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.graph.errors import GraphErrorDetails, GraphRequestError
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.discovery import (
    TeamsDestinationDiscoveryResult,
    discover_operator_self_chat,
    discover_test_user_one_to_one_chat,
)
from mono365.teams.membership import (
    MemberVerificationStatus,
    is_allowed_checkpoint_chat_type,
    verify_one_to_one_test_members,
    verify_self_chat_members,
)
from mono365.teams.messaging import TeamsGraphClient, TeamsGraphMessageResult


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
    if destination.kind is TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        if not destination.peer_object_id or not destination.peer_object_id.strip():
            raise TeamsDestinationSessionError(
                "Verified test-user destination is missing peer identity."
            )


def _revalidate_destination_membership(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    *,
    operator_object_id: str,
) -> None:
    chat = client.get_chat(destination.chat_id)
    if not is_allowed_checkpoint_chat_type(chat):
        raise TeamsDestinationSessionError(
            "Destination chat type is not an allowed one-on-one conversation."
        )
    member_result = client.list_chat_members(destination.chat_id)
    if not member_result.complete:
        raise TeamsDestinationSessionError(
            "Destination membership could not be revalidated completely "
            "(pagination safety limit)."
        )
    if destination.kind is TeamsDestinationKind.OPERATOR_SELF_CHAT:
        verification = verify_self_chat_members(
            member_result.items,
            operator_object_id=operator_object_id,
        )
    else:
        assert destination.peer_object_id is not None
        verification = verify_one_to_one_test_members(
            member_result.items,
            operator_object_id=operator_object_id,
            peer_object_id=destination.peer_object_id,
        )
    if verification.status is not MemberVerificationStatus.VERIFIED:
        raise TeamsDestinationSessionError(
            "Verified destination membership changed or is no longer authoritative. "
            f"{verification.detail}"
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
    _revalidate_destination_membership(
        client,
        destination,
        operator_object_id=operator_id,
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


__all__ = [
    "TeamsCheckpointSendResult",
    "TeamsDestinationDiscoveryResult",
    "TeamsDestinationSessionError",
    "destination_matches_session",
    "discover_operator_self_chat",
    "discover_test_user_one_to_one_chat",
    "graph_error_message",
    "send_checkpoint_test_message",
]
