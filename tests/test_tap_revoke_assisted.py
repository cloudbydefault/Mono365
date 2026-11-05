"""TapRevokeController assisted user resolution."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.assisted_resolution import AssistedResolutionResult
from mono365.actions.tap_revocation import TapRevokeOutcome, TapRevokeResult
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.ui.tap_revoke_state import TapRevokeController, TapRevokeSearchPayload

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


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
        display_name="Adele Vance",
        user_principal_name="adele@contoso.com",
        mail="adele@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=None,
        department=None,
        company_name=None,
        job_title=None,
    )


def test_resolve_user_re_fetches_by_object_id(qapp, qtbot) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    users_api = MagicMock()
    service.graph_client.return_value = MagicMock()
    service.graph_users.return_value = users_api

    live = _user()
    target = MagicMock()
    target.is_resolved = True
    target.live_user = live
    target.resolution_error = None
    users_api.get.return_value = live

    controller = TapRevokeController(service)
    payloads: list = []
    controller.resolve_completed.connect(payloads.append)

    with patch(
        "mono365.ui.tap_revoke_state.resolve_manual_users",
        return_value=(target,),
    ):
        with patch("mono365.ui.tap_revoke_state.GraphUsers", return_value=users_api):
            controller.resolve_user("adele@contoso.com")
            qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    users_api.get.assert_called_once_with(TARGET)
    assert len(payloads) == 1
    assert payloads[0].live is live


def test_confirm_user_by_id_uses_graph_get(qapp, qtbot) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    users_api = MagicMock()
    service.graph_client.return_value = MagicMock()
    live = _user()
    users_api.get.return_value = live

    controller = TapRevokeController(service)
    payloads: list = []
    controller.confirm_user_completed.connect(payloads.append)

    with patch("mono365.ui.tap_revoke_state.GraphUsers", return_value=users_api):
        controller.confirm_selected_user(
            TARGET,
            input_token="Adele",
            search_generation=1,
            search_tenant_id=TENANT,
        )
        qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    users_api.get.assert_called_once_with(TARGET)
    assert payloads[0].live is live


def test_confirm_selected_user_rejects_stale_session(qapp) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 2
    controller = TapRevokeController(service)
    with pytest.raises(ValueError, match="session changed"):
        controller.confirm_selected_user(
            TARGET,
            input_token="Adele",
            search_generation=1,
            search_tenant_id=TENANT,
        )


def test_resolve_user_unresolved(qapp, qtbot) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    service.graph_client.return_value = MagicMock()
    target = MagicMock()
    target.is_resolved = False
    target.live_user = None
    target.resolution_error = "No matching live user was found in the connected tenant."

    controller = TapRevokeController(service)
    payloads: list = []
    controller.resolve_completed.connect(payloads.append)

    with patch(
        "mono365.ui.tap_revoke_state.resolve_manual_users",
        return_value=(target,),
    ):
        controller.resolve_user("unknown@contoso.com")
        qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    assert payloads[0].live is None
    assert payloads[0].message is not None


def test_resolve_user_by_object_id_token(qapp, qtbot) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    users_api = MagicMock()
    service.graph_client.return_value = MagicMock()
    live = _user()
    target = MagicMock()
    target.is_resolved = True
    target.live_user = live
    target.resolution_error = None
    users_api.get.return_value = live

    controller = TapRevokeController(service)
    with patch(
        "mono365.ui.tap_revoke_state.resolve_manual_users",
        return_value=(target,),
    ) as resolve_mock:
        with patch("mono365.ui.tap_revoke_state.GraphUsers", return_value=users_api):
            controller.resolve_user(TARGET)
            qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    resolve_mock.assert_called_once()
    assert resolve_mock.call_args.args[0] == (TARGET,)


def test_search_done_drops_stale_token(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    controller = TapRevokeController(service)
    controller._search_token = 2
    received: list = []
    controller.search_completed.connect(received.append)
    worker = MagicMock()
    payload = TapRevokeSearchPayload(
        result=AssistedResolutionResult(
            original_input_token="adele",
            search_text="adele",
            candidates=(),
        ),
        graph_generation=1,
        tenant_id=TENANT,
        search_token=1,
        search_text="adele",
    )
    controller._search_done(worker, payload, 1)
    assert received == []


def test_inspect_user_revalidates_object_id(qapp, qtbot) -> None:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    client = MagicMock()
    service.graph_client.return_value = client
    users_api = MagicMock()
    live = _user()
    users_api.get.return_value = live

    controller = TapRevokeController(service)
    payloads: list = []
    controller.inspect_completed.connect(payloads.append)

    with patch("mono365.ui.tap_revoke_state.GraphUsers", return_value=users_api):
        with patch(
            "mono365.ui.tap_revoke_state.inspect_tap_for_user",
            return_value=(
                None,
                TapRevokeResult(
                    TapRevokeOutcome.NOT_FOUND,
                    "No Temporary Access Pass method exists for this user.",
                ),
            ),
        ) as inspect_mock:
            controller.inspect_user(live)
            qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    users_api.get.assert_called_once_with(TARGET)
    inspect_mock.assert_called_once()
    assert inspect_mock.call_args.args[1].id == TARGET
