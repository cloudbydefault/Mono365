"""TapRevokeController session binding before Graph DELETE."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.tap_revocation import TapRevokeOutcome, TapRevokeSessionBinding
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.ui.tap_revoke_state import TapRevokeController

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
METHOD_ID = "00000000-0000-0000-0000-000000000099"


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
    )


def _user() -> LiveUser:
    return LiveUser(
        id=TARGET,
        display_name="Adele",
        user_principal_name="adele@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=None,
        department=None,
        company_name=None,
        job_title=None,
    )


def _method() -> TapAuthenticationMethod:
    return TapAuthenticationMethod(
        method_id=METHOD_ID,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )


def _binding() -> TapRevokeSessionBinding:
    return TapRevokeSessionBinding(
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        session_generation=1,
        verified_upn="adele@contoso.com",
    )


def test_controller_revoke_rejects_stale_binding_before_worker(qapp) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 2
    controller = TapRevokeController(service)
    with pytest.raises(ValueError, match="session changed"):
        controller.revoke(user=_user(), method=_method(), binding=_binding())


def test_controller_passes_live_session_resolver(qapp, qtbot) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    service.graph_client.return_value = MagicMock()
    service.mutation_client.return_value = MagicMock()
    controller = TapRevokeController(service)
    captured: list = []

    def capture_revoke(*_args, **kwargs):
        captured.append(kwargs.get("resolve_live_session"))
        from mono365.actions.tap_revocation import TapRevokeResult

        return TapRevokeResult(TapRevokeOutcome.BLOCKED, "stopped for test")

    with patch(
        "mono365.ui.tap_revoke_state.revoke_temporary_access_pass",
        side_effect=capture_revoke,
    ):
        controller.revoke(user=_user(), method=_method(), binding=_binding())
        qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    assert len(captured) == 1
    service.generation = 5
    session, generation = captured[0]()
    assert session is service.session
    assert generation == 5
