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
from mono365.teams.tap_message import format_tap_teams_message
from mono365.teams.tap_sharing_policy import require_real_tap_teams_transmission_allowed
from mono365.teams.tap_validation import validate_taps_for_teams_send

_POST_201_UNCERTAIN_CODES = frozenset(
    {
        "missing_message_id",
        "invalid_json",
        "invalid_response",
    }
)

_DELIVERY_UNCERTAIN_AFTER_201 = (
    "Delivery uncertain. Microsoft Graph returned HTTP 201 but did not confirm "
    "a usable message identifier. The message may already exist in Teams. "
    "Inspect the Teams conversation before attempting anything else."
)


def _graph_post_201_delivery_uncertain(error: GraphRequestError) -> bool:
    details = error.details
    return (
        details.status == 201
        and (details.code or "").casefold() in _POST_201_UNCERTAIN_CODES
    )


def _raise_delivery_uncertain(
    *,
    request_id: str | None,
    message: str,
    http_status: int | None = 201,
) -> None:
    raise GraphRequestError(
        GraphErrorDetails(
            status=http_status,
            code="delivery_uncertain",
            message=message,
            request_id=request_id,
            retries=0,
        )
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
) -> TeamsTapShareSendResult:
    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Checkpoint B supports verified one-to-one coworker destinations only."
        )
    require_real_tap_teams_transmission_allowed(session)
    taps = validate_taps_for_teams_send(credentials)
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
        _raise_delivery_uncertain(
            request_id=error.details.request_id,
            http_status=None,
            message=(
                "Delivery uncertain. The Teams message may not have been sent. "
                "Inspect the Teams conversation before attempting anything else."
            ),
        )
    except GraphRequestError as error:
        if _graph_post_201_delivery_uncertain(error):
            _raise_delivery_uncertain(
                request_id=error.details.request_id,
                message=_DELIVERY_UNCERTAIN_AFTER_201,
            )
        raise
    if graph_result.http_status != 201 or not graph_result.message_id:
        _raise_delivery_uncertain(
            request_id=graph_result.request_id,
            message=(
                "Delivery uncertain. Microsoft Graph did not confirm the message. "
                "Inspect the Teams conversation before attempting anything else."
            ),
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
