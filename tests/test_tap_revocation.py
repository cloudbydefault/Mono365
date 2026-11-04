"""Revoke Temporary Access Pass via Microsoft Graph."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from mono365.actions.tap_revocation import (
    TapRevokeOutcome,
    TapRevokeSessionBinding,
    build_tap_revoke_session_binding,
    inspect_tap_for_user,
    revoke_temporary_access_pass,
    verify_tap_revoke_session_binding,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.graph.tap_methods import (
    TapMethodReadError,
    _parse_method,
    list_user_tap_methods,
    read_user_tap_method_state,
)

TENANT = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OPERATOR_B = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
METHOD_ID = "00000000-0000-0000-0000-000000000099"
SECRET = "SUPER-SECRET-TAP-VALUE"
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)


def _user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET,
        "display_name": "Adele Vance",
        "user_principal_name": "adele@contoso.com",
        "mail": None,
        "account_enabled": True,
        "user_type": "Member",
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _session(
    *,
    caps: frozenset[GraphCapability] | None = None,
    without_operator: bool = False,
    tenant_id: str = TENANT,
    operator_object_id: str = OPERATOR,
) -> GraphSession:
    operator = None
    if not without_operator:
        operator = OperatorIdentity(
            object_id=operator_object_id,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        )
    return GraphSession(
        tenant_id,
        "Operator",
        "operator@contoso.com",
        "home",
        caps or frozenset({GraphCapability.USER_TAP_READWRITE, GraphCapability.USERS_READ}),
        NOW,
        operator,
    )


def _binding(*, generation: int = 1, verified_upn: str = "adele@contoso.com") -> TapRevokeSessionBinding:
    return TapRevokeSessionBinding(
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        session_generation=generation,
        verified_upn=verified_upn,
    )


class _LiveSessionState:
    __slots__ = ("session", "generation")

    def __init__(self, session: GraphSession | None, generation: int) -> None:
        self.session = session
        self.generation = generation


def _live_session(
    session: GraphSession | None = None,
    *,
    generation: int = 1,
) -> Callable[[], tuple[GraphSession | None, int]]:
    state = _LiveSessionState(session if session is not None else _session(), generation)

    def resolve() -> tuple[GraphSession | None, int]:
        return state.session, state.generation

    resolve._tap_state = state  # type: ignore[attr-defined]
    return resolve


# Shapes from Microsoft Graph v1.0 TAP method GET/LIST documentation.
OFFICIAL_GRAPH_GET_METHOD = {
    "@odata.type": "#microsoft.graph.temporaryAccessPassAuthenticationMethod",
    "id": "f6549927-5719-427c-8753-3048172339e02",
    "temporaryAccessPass": None,
    "createdDateTime": "2022-01-13T00:39:30.593Z",
    "startDateTime": "2022-01-13T00:39:30.593Z",
    "lifetimeInMinutes": 60,
    "isUsableOnce": True,
    "isUsable": True,
}

OFFICIAL_GRAPH_LIST_RESPONSE = {
    "@odata.context": (
        "https://graph.microsoft.com/v1.0/$metadata#users('user-id')"
        "/authentication/temporaryAccessPassMethods"
    ),
    "value": [OFFICIAL_GRAPH_GET_METHOD],
}


def _method_payload(**extra: object) -> dict:
    payload = {
        "id": METHOD_ID,
        "createdDateTime": "2026-11-04T12:00:00Z",
        "startDateTime": "2026-11-04T12:00:00Z",
        "lifetimeInMinutes": 60,
        "isUsableOnce": True,
        "isUsable": True,
    }
    payload.update(extra)
    return payload


def test_parse_method_rejects_secret_field() -> None:
    with pytest.raises(TapMethodReadError):
        _parse_method({**_method_payload(), "temporaryAccessPass": SECRET})


def test_parse_method_accepts_null_temporary_access_pass() -> None:
    method = _parse_method({**_method_payload(), "temporaryAccessPass": None})
    assert method.method_id == METHOD_ID


def test_parse_official_graph_get_example_with_null_secret() -> None:
    method = _parse_method(OFFICIAL_GRAPH_GET_METHOD)
    assert method.method_id == "f6549927-5719-427c-8753-3048172339e02"
    assert method.lifetime_minutes == 60


def test_list_official_graph_example_with_null_secret() -> None:
    client = MagicMock()
    client.get.return_value = OFFICIAL_GRAPH_LIST_RESPONSE
    methods = list_user_tap_methods(client, TARGET)
    assert len(methods) == 1
    assert methods[0].method_id == OFFICIAL_GRAPH_GET_METHOD["id"]


def test_read_state_malformed_collection() -> None:
    client = MagicMock()
    client.get.return_value = {"value": "not-a-list"}
    method, error = read_user_tap_method_state(client, TARGET)
    assert method is None
    assert error is not None
    assert "unexpected" in error.casefold()


def test_inspect_missing_operator_identity() -> None:
    client = MagicMock()
    client.get.return_value = {"value": [_method_payload()]}
    method, error = inspect_tap_for_user(client, _user(), session=_session(without_operator=True))
    assert method is None
    assert error is not None
    assert error.outcome is TapRevokeOutcome.BLOCKED


def test_read_state_no_tap() -> None:
    client = MagicMock()
    client.get.return_value = {"value": []}
    method, error = read_user_tap_method_state(client, TARGET)
    assert method is None
    assert error is None


def test_read_state_multiple_methods_fail_closed() -> None:
    client = MagicMock()
    client.get.return_value = {
        "value": [_method_payload(), _method_payload(id="00000000-0000-0000-0000-000000000002")]
    }
    method, error = read_user_tap_method_state(client, TARGET)
    assert method is None
    assert error is not None
    assert "Multiple" in error


def test_inspect_active_tap() -> None:
    client = MagicMock()
    client.get.return_value = {"value": [_method_payload()]}
    method, error = inspect_tap_for_user(client, _user(), session=_session())
    assert error is None
    assert method is not None
    assert method.status_label(now=NOW) == "Active"


def test_inspect_expired_tap() -> None:
    client = MagicMock()
    client.get.return_value = {
        "value": [
            {
                "id": METHOD_ID,
                "createdDateTime": "2020-01-01T00:00:00Z",
                "startDateTime": "2020-01-01T00:00:00Z",
                "lifetimeInMinutes": 1,
                "isUsableOnce": False,
                "isUsable": False,
            }
        ]
    }
    method, error = inspect_tap_for_user(client, _user(), session=_session())
    assert error is None
    assert method is not None
    assert method.status_label(now=NOW) == "Not usable"


def test_inspect_permission_denied() -> None:
    client = MagicMock()
    client.get.side_effect = GraphPermissionError(
        GraphErrorDetails(status=403, code="accessDenied", message="denied", request_id="r1")
    )
    method, error = inspect_tap_for_user(client, _user(), session=_session())
    assert method is None
    assert error is not None
    assert error.outcome is TapRevokeOutcome.FAILED
    assert "denied" in error.message.casefold()


def test_inspect_missing_capability() -> None:
    client = MagicMock()
    method, error = inspect_tap_for_user(
        client,
        _user(),
        session=_session(caps=frozenset({GraphCapability.USERS_READ})),
    )
    assert method is None
    assert error is not None
    assert error.outcome is TapRevokeOutcome.PERMISSION_DENIED


def test_revoke_success() -> None:
    from mono365.graph.tap_methods import TapAuthenticationMethod, _parse_method

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_temporary_access_pass_method.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-1",
        payload=None,
    )
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.REVOKED
    mutation.delete_temporary_access_pass_method.assert_called_once_with(TARGET, METHOD_ID)


def test_revoke_unexpected_2xx_still_present_is_uncertain() -> None:
    from mono365.graph.tap_methods import _parse_method

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_temporary_access_pass_method.return_value = GraphMutationResult(
        success=True,
        status=200,
        request_id="req-200",
        payload=None,
    )
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.UNCERTAIN
    assert read.get.call_count >= 2


def test_revoke_unexpected_2xx_gone_after_verify() -> None:
    from mono365.graph.tap_methods import _parse_method

    read = MagicMock()
    read.get.side_effect = [
        _method_payload(),
        GraphNotFoundError(
            GraphErrorDetails(status=404, code="NotFound", message="gone", request_id="r2")
        ),
    ]
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_temporary_access_pass_method.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="req-202",
        payload=None,
    )
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.REVOKED


def test_revoke_delete_permission_denied() -> None:
    from mono365.graph.tap_methods import TapAuthenticationMethod

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_temporary_access_pass_method.side_effect = GraphPermissionError(
        GraphErrorDetails(status=403, code="accessDenied", message="denied", request_id="r403")
    )
    expected = TapAuthenticationMethod(
        method_id=METHOD_ID,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.PERMISSION_DENIED


def test_revoke_session_generation_mismatch_skips_delete() -> None:
    from mono365.graph.tap_methods import _parse_method

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(generation=1),
        resolve_live_session=_live_session(generation=2),
    )
    assert result.outcome is TapRevokeOutcome.BLOCKED
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_tenant_change_skips_delete() -> None:
    from mono365.graph.tap_methods import _parse_method

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    expected = _parse_method(_method_payload())
    other_tenant = "22222222-2222-4222-8222-222222222222"
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(_session(tenant_id=other_tenant)),
    )
    assert result.outcome is TapRevokeOutcome.BLOCKED
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_tenant_changes_during_revalidation_skips_delete() -> None:
    from mono365.graph.tap_methods import _parse_method

    live = _live_session(_session(), generation=1)
    read = MagicMock()

    def revalidate_during_tenant_switch(*_args: object, **_kwargs: object) -> dict:
        live._tap_state.session = _session(tenant_id=TENANT_B)
        return {**_method_payload(), "temporaryAccessPass": None}

    read.get.side_effect = revalidate_during_tenant_switch
    mutation = MagicMock(spec=GraphMutationClient)
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=live,
    )
    assert result.outcome is TapRevokeOutcome.BLOCKED
    assert "tenant" in result.message.casefold()
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_sign_out_during_revalidation_skips_delete() -> None:
    from mono365.graph.tap_methods import TapAuthenticationMethod

    live = _live_session(_session(), generation=1)
    read = MagicMock()

    def revalidate_during_sign_out(*_args: object, **_kwargs: object) -> dict:
        live._tap_state.session = None
        live._tap_state.generation = 2
        return _method_payload()

    read.get.side_effect = revalidate_during_sign_out
    mutation = MagicMock(spec=GraphMutationClient)
    expected = TapAuthenticationMethod(
        method_id=METHOD_ID,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=live,
    )
    assert result.outcome is TapRevokeOutcome.BLOCKED
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_operator_changes_during_revalidation_skips_delete() -> None:
    from mono365.graph.tap_methods import _parse_method

    live = _live_session(_session(), generation=1)
    read = MagicMock()

    def revalidate_during_operator_switch(*_args: object, **_kwargs: object) -> dict:
        live._tap_state.session = _session(operator_object_id=OPERATOR_B)
        return _method_payload()

    read.get.side_effect = revalidate_during_operator_switch
    mutation = MagicMock(spec=GraphMutationClient)
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=live,
    )
    assert result.outcome is TapRevokeOutcome.BLOCKED
    assert "operator" in result.message.casefold()
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_upn_mismatch_skips_delete() -> None:
    from mono365.graph.tap_methods import _parse_method

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(verified_upn="other@contoso.com"),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.BLOCKED
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_build_and_verify_binding() -> None:
    binding, error = build_tap_revoke_session_binding(
        _session(),
        session_generation=3,
        verified_upn="adele@contoso.com",
    )
    assert error is None
    assert binding is not None
    assert verify_tap_revoke_session_binding(binding, _session(), session_generation=3) is None
    assert (
        verify_tap_revoke_session_binding(binding, _session(), session_generation=4) is not None
    )


def test_revoke_method_changed_aborts() -> None:
    from mono365.graph.tap_methods import _parse_method

    read = MagicMock()
    read.get.return_value = {**_method_payload(), "lifetimeInMinutes": 120}
    mutation = MagicMock(spec=GraphMutationClient)
    expected = _parse_method(_method_payload())
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.METHOD_CHANGED
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_network_uncertain_on_revalidate() -> None:
    from mono365.graph.tap_methods import TapAuthenticationMethod

    read = MagicMock()
    read.get.side_effect = GraphNetworkError(
        GraphErrorDetails(status=None, code="network_error", message="offline", request_id=None)
    )
    mutation = MagicMock(spec=GraphMutationClient)
    expected = TapAuthenticationMethod(
        method_id=METHOD_ID,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.UNCERTAIN
    mutation.delete_temporary_access_pass_method.assert_not_called()


def test_revoke_delete_not_found() -> None:
    from mono365.graph.tap_methods import TapAuthenticationMethod

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_temporary_access_pass_method.side_effect = GraphRequestError(
        GraphErrorDetails(status=404, code="NotFound", message="gone", request_id="r404")
    )
    expected = TapAuthenticationMethod(
        method_id=METHOD_ID,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.NOT_FOUND


def test_revoke_delete_network_uncertain() -> None:
    from mono365.graph.tap_methods import TapAuthenticationMethod

    read = MagicMock()
    read.get.return_value = _method_payload()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_temporary_access_pass_method.side_effect = GraphNetworkError(
        GraphErrorDetails(status=None, code="network_error", message="offline", request_id="r-net")
    )
    expected = TapAuthenticationMethod(
        method_id=METHOD_ID,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )
    result = revoke_temporary_access_pass(
        read,
        mutation,
        user=_user(),
        expected=expected,
        binding=_binding(),
        resolve_live_session=_live_session(),
    )
    assert result.outcome is TapRevokeOutcome.UNCERTAIN


def test_revoke_no_secret_in_logs(caplog) -> None:
    client = MagicMock()
    client.get.return_value = {
        "value": [{**_method_payload(), "temporaryAccessPass": None}]
    }
    with caplog.at_level(logging.DEBUG):
        list_user_tap_methods(client, TARGET)
    assert SECRET not in caplog.text
