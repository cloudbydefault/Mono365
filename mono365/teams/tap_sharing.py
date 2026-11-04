"""Checkpoint B/D: send verified TAP bundles to Teams."""

from __future__ import annotations

from collections.abc import Callable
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
from mono365.teams.tap_card import (
    TapAdaptiveCardError,
    build_tap_adaptive_card,
    build_teams_graph_adaptive_message_body,
    is_synthetic_tap_card_test_bundle,
    is_synthetic_tap_hybrid_two_account_test_bundle,
    synthetic_tap_card_test_credentials,
    synthetic_tap_card_two_account_test_credentials,
    validate_tap_card_graph_payload_size,
)
from mono365.teams.tap_graph_message import (
    TapGraphHtmlMessageError,
    build_tap_graph_html_message_body,
)
from mono365.teams.tap_hybrid_message import (
    TapHybridMessageError,
    build_tap_hybrid_graph_message_body,
)
from mono365.teams.tap_message import format_tap_teams_message
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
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
    *,
    presentation_format: TapTeamsPresentationFormat = TapTeamsPresentationFormat.STANDARD_MESSAGE,
) -> TeamsTapShareSendResult:
    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Checkpoint B supports verified one-to-one coworker destinations only."
        )
    require_real_tap_teams_transmission_allowed(session)
    taps = validate_taps_for_teams_send(credentials)
    _prepare_verified_destination(client, destination, session)

    def deliver() -> TeamsGraphMessageResult:
        if presentation_format is TapTeamsPresentationFormat.RICH_ADAPTIVE_CARD:
            return _send_adaptive_card_message(client, destination, taps)
        if presentation_format is TapTeamsPresentationFormat.NATIVE_GRAPH_HTML:
            return _send_graph_html_message(client, destination, taps)
        if presentation_format is TapTeamsPresentationFormat.HYBRID_ADAPTIVE_CARD_COPY:
            return _send_hybrid_message(client, destination, taps)
        content = format_tap_teams_message(taps)
        return client.send_teams_chat_text_message(destination, content=content)

    graph_result = _post_with_delivery_safety(deliver)
    return TeamsTapShareSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Microsoft Graph accepted the message (HTTP 201). Delivery to Teams "
            "is not the same as recipients having read it."
        ),
        tap_count=len(taps),
    )


def send_synthetic_tap_adaptive_card_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> TeamsTapShareSendResult:
    """Send a labeled synthetic Adaptive Card for Teams rendering validation only."""

    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Synthetic Adaptive Card tests require a verified one-to-one coworker chat."
        )
    _prepare_verified_destination(client, destination, session)
    synthetic = synthetic_tap_card_test_credentials()
    if not is_synthetic_tap_card_test_bundle(synthetic):
        raise TeamsDestinationSessionError(
            "Synthetic Adaptive Card test credentials are misconfigured."
        )

    def deliver() -> TeamsGraphMessageResult:
        return _send_adaptive_card_message(client, destination, synthetic)

    graph_result = _post_with_delivery_safety(deliver)
    return TeamsTapShareSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Synthetic Adaptive Card test accepted by Microsoft Graph (HTTP 201). "
            "No real TAP credentials were transmitted."
        ),
        tap_count=0,
    )


def send_synthetic_tap_graph_codeblock_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> TeamsTapShareSendResult:
    """Send the synthetic native Graph HTML TAP layout (Settings experiment)."""

    return send_synthetic_tap_native_graph_message_test_message(
        client,
        destination,
        session,
    )


def send_synthetic_tap_native_graph_message_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> TeamsTapShareSendResult:
    """Send synthetic native Graph HTML TAP message for Teams layout validation."""

    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Synthetic native Graph HTML tests require a verified one-to-one coworker chat."
        )
    _prepare_verified_destination(client, destination, session)
    synthetic = synthetic_tap_card_test_credentials()
    if not is_synthetic_tap_card_test_bundle(synthetic):
        raise TeamsDestinationSessionError(
            "Synthetic native Graph HTML test credentials are misconfigured."
        )

    def deliver() -> TeamsGraphMessageResult:
        return _send_graph_html_message(client, destination, synthetic)

    graph_result = _post_with_delivery_safety(deliver)
    return TeamsTapShareSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Synthetic native Graph HTML TAP message accepted by Microsoft Graph (HTTP 201). "
            "Confirm native Copy on each code block in Teams. "
            "No real TAP credentials were transmitted."
        ),
        tap_count=0,
    )


def send_synthetic_tap_hybrid_card_copy_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> TeamsTapShareSendResult:
    """Send synthetic Adaptive Card + native codeblock hybrid (Settings experiment)."""

    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Synthetic hybrid tests require a verified one-to-one coworker chat."
        )
    _prepare_verified_destination(client, destination, session)
    synthetic = synthetic_tap_card_test_credentials()
    if not is_synthetic_tap_card_test_bundle(synthetic):
        raise TeamsDestinationSessionError(
            "Synthetic hybrid test credentials are misconfigured."
        )

    def deliver() -> TeamsGraphMessageResult:
        return _send_hybrid_message(client, destination, synthetic)

    graph_result = _post_with_delivery_safety(deliver)
    return TeamsTapShareSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Synthetic hybrid TAP message accepted by Microsoft Graph (HTTP 201). "
            "Confirm Adaptive Card layout and native Copy on the credential block. "
            "No real TAP credentials were transmitted."
        ),
        tap_count=0,
    )


def send_synthetic_tap_hybrid_two_account_test_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> TeamsTapShareSendResult:
    """Send two-account synthetic hybrid message for pairing validation."""

    if destination.kind is not TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE:
        raise TeamsDestinationSessionError(
            "Synthetic hybrid two-account tests require a verified one-to-one coworker chat."
        )
    _prepare_verified_destination(client, destination, session)
    synthetic = synthetic_tap_card_two_account_test_credentials()
    if not is_synthetic_tap_hybrid_two_account_test_bundle(synthetic):
        raise TeamsDestinationSessionError(
            "Synthetic hybrid two-account test credentials are misconfigured."
        )

    def deliver() -> TeamsGraphMessageResult:
        return _send_hybrid_message(client, destination, synthetic)

    graph_result = _post_with_delivery_safety(deliver)
    return TeamsTapShareSendResult(
        destination=destination,
        graph_result=graph_result,
        delivery_note=(
            "Synthetic two-account hybrid TAP message accepted by Microsoft Graph (HTTP 201). "
            "Confirm each numbered Copy block matches its account on the card. "
            "No real TAP credentials were transmitted."
        ),
        tap_count=0,
    )


def _prepare_verified_destination(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    session: GraphSession,
) -> None:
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


def _send_graph_html_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    credentials: tuple[EphemeralCredential, ...],
) -> TeamsGraphMessageResult:
    try:
        body = build_tap_graph_html_message_body(credentials)
    except TapGraphHtmlMessageError as error:
        raise TeamsDestinationSessionError(str(error)) from error
    return client.send_teams_chat_message_body(destination, body=body)


def _send_hybrid_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    credentials: tuple[EphemeralCredential, ...],
) -> TeamsGraphMessageResult:
    try:
        body = build_tap_hybrid_graph_message_body(credentials)
    except TapHybridMessageError as error:
        raise TeamsDestinationSessionError(str(error)) from error
    return client.send_teams_chat_message_body(destination, body=body)


def _send_adaptive_card_message(
    client: TeamsGraphClient,
    destination: TeamsDestination,
    credentials: tuple[EphemeralCredential, ...],
) -> TeamsGraphMessageResult:
    try:
        card = build_tap_adaptive_card(credentials)
        body = build_teams_graph_adaptive_message_body(card)
        validate_tap_card_graph_payload_size(body)
    except (TapAdaptiveCardError, ValueError) as error:
        raise TeamsDestinationSessionError(str(error)) from error
    return client.send_teams_chat_message_body(destination, body=body)


def _post_with_delivery_safety(
    deliver: Callable[[], TeamsGraphMessageResult],
) -> TeamsGraphMessageResult:
    try:
        graph_result = deliver()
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
    return graph_result


__all__ = [
    "TeamsTapShareSendResult",
    "send_synthetic_tap_adaptive_card_test_message",
    "send_synthetic_tap_graph_codeblock_test_message",
    "send_synthetic_tap_hybrid_card_copy_test_message",
    "send_synthetic_tap_hybrid_two_account_test_message",
    "send_synthetic_tap_native_graph_message_test_message",
    "send_tap_share_message",
]
