"""Checkpoint B: send verified TAP bundles to Teams."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.ephemeral import EphemeralCredential
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphRequestError
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.integration import (
    TeamsDestinationSessionError,
    destination_matches_session,
)
from mono365.teams.integration import _revalidate_destination_membership
from mono365.teams.messaging import TeamsGraphClient, TeamsGraphMessageResult
from mono365.teams.operator_identity import (
    TeamsOperatorIdentityError,
    operator_object_id_from_me_profile,
)
from mono365.teams.tap_message import format_tap_teams_message, shareable_tap_credentials
from mono365.teams.tap_sharing_policy import (
    TeamsTapSharingPolicyError,
    require_real_tap_teams_transmission_allowed,
)


@dataclass(frozen=True, slots=True)
class TeamsTapShareSendResult:
    destination: TeamsDestination
    graph_result: TeamsGraphMessageResult
    delivery_note: str
    tap_count: int


def send_tap_share_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
    credentials: tuple[EphemeralCredential, ...],
    *,
    transmission_allowed: bool | None = None,
) -> TeamsTapShareSendResult:
    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Checkpoint B supports verified one-to-one coworker destinations only."
        )
    taps = shareable_tap_credentials(credentials)
    if not taps:
        raise ValueError("No Temporary Access Pass credentials are available to share.")
    if transmission_allowed is not True:
        require_real_tap_teams_transmission_allowed()
    destination_matches_session(destination, session)
    profile = client.get_me_profile()
    try:
        operator_id = operator_object_id_from_me_profile(profile, session)
    except TeamsOperatorIdentityError as error:
        raise TeamsDestinationSessionError(str(error)) from error
    _revalidate_destination_membership(
        client,
        destination,
        operator_object_id=operator_id,
    )
    content = format_tap_teams_message(taps)
    try:
        graph_result = client.send_teams_chat_text_message(destination, content=content)
    except GraphNetworkError as error:
        raise GraphRequestError(
            GraphErrorDetails(
                status=error.details.status,
                code="delivery_uncertain",
                message="Delivery uncertain. The Teams message may not have been sent.",
                request_id=error.details.request_id,
                retries=0,
            )
        ) from error
    if graph_result.http_status != 201 or not graph_result.message_id:
        raise GraphRequestError(
            GraphErrorDetails(
                status=graph_result.http_status,
                code="delivery_uncertain",
                message="Delivery uncertain. Microsoft Graph did not confirm the message.",
                request_id=graph_result.request_id,
                retries=0,
            )
        )
    return TeamsTapShareSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Microsoft Graph accepted the message (HTTP 201). Delivery to Teams "
            "is not the same as recipients having read it."
        ),
        tap_count=len(taps),
    )


__all__ = [
    "TeamsTapShareSendResult",
    "send_tap_share_message",
]
