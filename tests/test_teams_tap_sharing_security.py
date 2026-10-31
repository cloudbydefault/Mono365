"""Focused security and policy tests for Teams TAP sharing."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphRequestError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.tap_sharing import send_tap_share_message
from mono365.teams.tap_sharing_policy import (
    TeamsTapSharingPolicyError,
    require_real_tap_teams_transmission_allowed,
)
from mono365.teams.tap_validation import validate_taps_for_teams_send

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.SIGN_IN, GraphCapability.TEAMS_CHAT_MESSAGE_SEND}),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _tap(**kwargs) -> EphemeralCredential:
    defaults = {
        "operation_id": "op-tap",
        "target_object_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        "target_upn": "user@contoso.com",
        "target_display_name": "User",
        "kind": EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        "secret_value": "SYNTH-TAP-VALUE",
        "expires_at": datetime(2099, 1, 1, tzinfo=timezone.utc),
    }
    defaults.update(kwargs)
    return EphemeralCredential(**defaults)


def _destination() -> TeamsDestination:
    return TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        label="1:1",
        verification_summary="verified",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="peer@contoso.com",
    )


def test_production_send_denied_without_authorization(monkeypatch) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    client = MagicMock()
    with pytest.raises(TeamsTapSharingPolicyError):
        send_tap_share_message(client, _destination(), _session(), (_tap(),))


def test_production_send_no_transmission_allowed_parameter() -> None:
    assert "transmission_allowed" not in inspect.signature(send_tap_share_message).parameters


def test_network_timeout_surfaces_delivery_uncertainty(monkeypatch) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    monkeypatch.setattr(
        "mono365.teams.tap_sharing._revalidate_destination_membership",
        lambda *args, **kwargs: None,
    )
    client = MagicMock()
    client.get_me_profile.return_value = {"id": OPERATOR}
    client.send_teams_chat_text_message.side_effect = GraphNetworkError(
        GraphErrorDetails(
            status=0,
            code="network",
            message="timeout",
            request_id=None,
            retries=0,
        )
    )
    with pytest.raises(GraphRequestError, match="Delivery uncertain"):
        send_tap_share_message(client, _destination(), _session(), (_tap(),))


def test_not_yet_valid_tap_rejected() -> None:
    future_start = NOW + timedelta(hours=1)
    tap = _tap(starts_at=future_start, expires_at=future_start + timedelta(hours=2))
    with pytest.raises(Exception, match="not yet valid"):
        validate_taps_for_teams_send((tap,), now=NOW)


def test_authorized_local_binding_still_documents_limits(monkeypatch) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    require_real_tap_teams_transmission_allowed(_session())
