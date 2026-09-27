"""Assisted user resolution ranking and plan replacement tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mono365.actions.assisted_resolution import (
    MatchStrength,
    build_assisted_action_target,
    derive_search_anchors,
    meaningful_query_length,
    rank_assisted_candidates,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.models import LiveUser
from mono365.graph.users import GraphUsers


def _adele() -> LiveUser:
    return LiveUser(
        id="e2980000-0000-0000-0000-000000000001",
        display_name="Adele Vance",
        user_principal_name="AdeleV@contoso.com",
        mail="AdeleV@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )


def _adam() -> LiveUser:
    return LiveUser(
        id="e2980000-0000-0000-0000-000000000002",
        display_name="Adam Vanstone",
        user_principal_name="AdamV@contoso.com",
        mail="AdamV@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )


def test_adel_van_ranks_adele_first_strong() -> None:
    ranked = rank_assisted_candidates(
        "adel van",
        (_adele(), _adam(), _unrelated()),
    )
    assert ranked.candidates
    assert ranked.candidates[0].display_name == "Adele Vance"
    assert ranked.candidates[0].strength is MatchStrength.STRONG


def test_exact_display_name_not_assisted_path() -> None:
    from mono365.actions.resolution import _resolve_one

    users = MagicMock()
    users.find_by_display_name.return_value = (_adele(),)
    target = _resolve_one("Adele Vance", users)
    assert target.is_resolved
    assert target.origin is ActionTargetOrigin.MANUAL_LIVE


def test_short_query_has_no_anchors() -> None:
    assert derive_search_anchors("ad") == ()
    assert meaningful_query_length("ad") < 3


def test_apostrophe_anchor_safe_for_graph_filter() -> None:
    client = MagicMock()
    client.get.return_value = {"value": []}
    users = GraphUsers(client)
    users._find_starts_with("O'Connor", limit=5)
    filter_value = client.get.call_args.kwargs["params"]["$filter"]
    assert "O''Connor" in filter_value


def test_candidate_deduplication_in_graph_users() -> None:
    client = MagicMock()
    user_payload = {
        "id": "same-id",
        "displayName": "Adele Vance",
        "userPrincipalName": "AdeleV@contoso.com",
        "mail": "AdeleV@contoso.com",
        "accountEnabled": True,
        "userType": "Member",
    }
    client.get.return_value = {"value": [user_payload]}
    users = GraphUsers(client)
    found = users.find_assisted_candidates("adel vance")
    assert len(found) == 1


def test_assisted_target_preserves_input_token() -> None:
    target = build_assisted_action_target(_adele(), "adel van")
    assert target.origin is ActionTargetOrigin.ASSISTED_LIVE
    assert target.input_token == "adel van"
    assert target.is_resolved


def test_replace_assisted_target_in_plan() -> None:
    from datetime import datetime

    from mono365.actions.definitions import ACTION_DISABLE_USERS, build_default_registry
    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.capabilities import GraphCapability
    from mono365.graph.models import GraphSession, OperatorIdentity

    registry = build_default_registry()
    engine = ActionEngine(registry)
    session = GraphSession(
        tenant_id="11111111-1111-4111-8111-111111111111",
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.USER_ENABLE_DISABLE_ACCOUNT}),
        connected_at=datetime(2026, 9, 24, 12, 0),
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    plan = engine.create_plan(ACTION_DISABLE_USERS, session)
    unresolved = ActionTarget(
        target_type="user",
        object_id=None,
        display_name=None,
        user_principal_name="adel van",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        input_token="adel van",
        resolution_error="blocked",
    )
    from mono365.actions.engine import _plan_targets_from_action_targets

    plan = plan.with_targets(_plan_targets_from_action_targets((unresolved,)))
    resolved = build_assisted_action_target(_adele(), "adel van")
    updated = engine.replace_assisted_target(
        plan,
        input_token="adel van",
        resolved=resolved,
    )
    assert updated.targets[0].target.is_resolved
    assert updated.targets[0].target.origin is ActionTargetOrigin.ASSISTED_LIVE


def test_ambiguous_candidates_both_ranked_no_auto_resolve() -> None:
    twin_a = LiveUser(
        id="11111111-1111-4111-8111-111111111101",
        display_name="Maria Garcia",
        user_principal_name="MariaG1@contoso.com",
        mail="MariaG1@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )
    twin_b = LiveUser(
        id="11111111-1111-4111-8111-111111111102",
        display_name="Maria Garcia",
        user_principal_name="MariaG2@contoso.com",
        mail="MariaG2@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )
    ranked = rank_assisted_candidates("maria garci", (twin_a, twin_b))
    assert len(ranked.candidates) == 2
    assert all(c.strength is MatchStrength.STRONG for c in ranked.candidates)


def test_snapshot_conflict_not_replaced_by_assisted() -> None:
    from datetime import datetime

    from mono365.actions.definitions import ACTION_DISABLE_USERS, build_default_registry
    from mono365.actions.engine import _plan_targets_from_action_targets
    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.capabilities import GraphCapability
    from mono365.graph.models import GraphSession, OperatorIdentity

    engine = ActionEngine(build_default_registry())
    session = GraphSession(
        tenant_id="11111111-1111-4111-8111-111111111111",
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.USER_ENABLE_DISABLE_ACCOUNT}),
        connected_at=datetime(2026, 9, 24, 12, 0),
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    plan = engine.create_plan(ACTION_DISABLE_USERS, session)
    conflict = ActionTarget(
        target_type="user",
        object_id="snap-id",
        display_name="Stale",
        user_principal_name="stale@contoso.com",
        origin=ActionTargetOrigin.SNAPSHOT,
        input_token="stale@contoso.com",
        resolution_error="conflict",
    )
    plan = plan.with_targets(_plan_targets_from_action_targets((conflict,)))
    resolved = build_assisted_action_target(_adele(), "stale@contoso.com")
    with pytest.raises(ValueError, match="Unresolved manual target"):
        engine.replace_assisted_target(
            plan,
            input_token="stale@contoso.com",
            resolved=resolved,
        )


def test_assisted_apply_rejects_stale_graph_generation(qapp) -> None:
    from unittest.mock import MagicMock

    from tests.test_action_flow_controller import FakeGraphService, RunPool

    from mono365.ui.action_state import ActionFlowController

    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock(), thread_pool=RunPool())
    controller._plan = MagicMock()
    service.generation = 2
    with pytest.raises(ValueError, match="Graph session changed"):
        controller._apply_assisted_selection(
            "adel van",
            _adele().id,
            search_generation=1,
            search_tenant_id=service.session.tenant_id,
        )


def test_assisted_search_uses_read_only_graph_get(qapp) -> None:
    from unittest.mock import MagicMock

    from tests.test_action_flow_controller import FakeGraphService, RunPool

    from mono365.ui.action_state import ActionFlowController

    service = FakeGraphService()
    service.users.find_assisted_candidates.return_value = (_adele(),)
    service.mutation.post = MagicMock(side_effect=AssertionError("no mutations"))
    controller = ActionFlowController(service, MagicMock(), thread_pool=RunPool())
    controller._plan = MagicMock()
    completed = []
    controller.assisted_search_completed.connect(completed.append)
    controller.start_assisted_search("adel van", "adel van")
    qapp.processEvents()
    assert completed
    service.users.find_assisted_candidates.assert_called_once()
    service.mutation.post.assert_not_called()


def test_probe_failure_raises_not_missing_prerequisites() -> None:
    from mono365.exchange.discovery import probe_environment
    from mono365.exchange.errors import ExchangeError

    worker = MagicMock()
    worker.request.return_value = MagicMock(
        ok=False,
        result=None,
        error_code="operation_failed",
        error_message="worker failed",
    )
    with pytest.raises(ExchangeError):
        probe_environment(worker)


def _unrelated() -> LiveUser:
    return LiveUser(
        id="e2980000-0000-0000-0000-000000000099",
        display_name="Zoe Qix",
        user_principal_name="zoe@contoso.com",
        mail="zoe@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )
