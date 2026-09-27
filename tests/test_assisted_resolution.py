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
        original_input_token="adel van",
    )
    assert ranked.candidates
    assert ranked.candidates[0].display_name == "Adele Vance"
    assert ranked.candidates[0].strength is MatchStrength.STRONG


def test_jdoe_detects_upn_local_part_similarity() -> None:
    user = LiveUser(
        id="e2980000-0000-0000-0000-000000000020",
        display_name="Quirk Zebra",
        user_principal_name="jdoe@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )
    ranked = rank_assisted_candidates(
        "jdoe",
        (user,),
        original_input_token="jdoe",
    )
    assert ranked.candidates
    assert "UPN similarity" in ranked.candidates[0].reasons


def test_jdoe_upn_local_part_ranks_without_display_match() -> None:
    unrelated = _unrelated()
    jdoe_user = LiveUser(
        id="e2980000-0000-0000-0000-000000000021",
        display_name="Quirk Zebra",
        user_principal_name="jdoe@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )
    ranked = rank_assisted_candidates(
        "jdoe",
        (unrelated, jdoe_user),
        original_input_token="jdoe",
    )
    assert ranked.candidates[0].user_principal_name == "jdoe@contoso.com"


def test_mail_local_part_similarity_detected() -> None:
    user = LiveUser(
        id="e2980000-0000-0000-0000-000000000022",
        display_name="Quirk Zebra",
        user_principal_name="other@contoso.com",
        mail="jdoe@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )
    ranked = rank_assisted_candidates(
        "jdo",
        (user,),
        original_input_token="jdo",
    )
    assert ranked.candidates
    assert "mail local-part similarity" in ranked.candidates[0].reasons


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
    ranked = rank_assisted_candidates(
        "maria garci",
        (twin_a, twin_b),
        original_input_token="maria garci",
    )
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


def _jonathan() -> LiveUser:
    return LiveUser(
        id="e2980000-0000-0000-0000-000000000010",
        display_name="Jonathan Duthil",
        user_principal_name="JonathanD@contoso.com",
        mail="JonathanD@contoso.com",
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=False,
    )


def test_rank_uses_search_text_not_original_input_token() -> None:
    ranked = rank_assisted_candidates(
        "Jonathan",
        (_jonathan(), _adele()),
        original_input_token="adel van",
    )
    assert ranked.original_input_token == "adel van"
    assert ranked.search_text == "Jonathan"
    assert ranked.candidates[0].display_name == "Jonathan Duthil"


class _HoldPool:
    def __init__(self) -> None:
        self.workers: list = []

    def start(self, worker) -> None:
        self.workers.append(worker)


def _search_payload(
    *,
    input_token: str,
    search_text: str,
    search_token: int,
    generation: int,
    tenant_id: str,
) -> object:
    from mono365.actions.assisted_resolution import AssistedResolutionResult
    from mono365.ui.action_state import AssistedSearchPayload

    return AssistedSearchPayload(
        input_token=input_token,
        search_text=search_text,
        result=AssistedResolutionResult(
            original_input_token=input_token,
            search_text=search_text,
            candidates=(),
        ),
        graph_generation=generation,
        tenant_id=tenant_id,
        search_token=search_token,
    )


def test_stale_assisted_search_completion_ignored(qapp) -> None:
    from unittest.mock import MagicMock

    from tests.test_action_flow_controller import FakeGraphService

    from mono365.ui.action_state import ActionFlowController

    service = FakeGraphService()
    pool = _HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    completed: list = []
    controller.assisted_search_completed.connect(completed.append)
    controller.start_assisted_search("token-a", "token-a")
    worker_a = pool.workers[0]
    controller.start_assisted_search("token-b", "token-b")
    worker_b = pool.workers[1]
    controller._assisted_search_done(
        worker_b,
        _search_payload(
            input_token="token-b",
            search_text="token-b",
            search_token=worker_b.token,
            generation=service.generation,
            tenant_id=service.session.tenant_id,
        ),
    )
    assert len(completed) == 1
    assert completed[0].input_token == "token-b"
    controller._assisted_search_done(
        worker_a,
        _search_payload(
            input_token="token-a",
            search_text="token-a",
            search_token=worker_a.token,
            generation=service.generation,
            tenant_id=service.session.tenant_id,
        ),
    )
    assert len(completed) == 1


def test_stale_graph_generation_search_error_ignored(qapp) -> None:
    from unittest.mock import MagicMock

    from tests.test_action_flow_controller import FakeGraphService

    from mono365.ui.action_state import ActionFlowController

    service = FakeGraphService()
    pool = _HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    failed: list = []
    controller.assisted_search_failed.connect(failed.append)
    controller.start_assisted_search("token-a", "token-a")
    worker = pool.workers[0]
    service.generation = 2
    controller._assisted_search_error(worker, "graph error from stale session")
    assert failed == []


def test_stale_assisted_search_error_ignored_after_newer_success(qapp) -> None:
    from unittest.mock import MagicMock

    from tests.test_action_flow_controller import FakeGraphService

    from mono365.ui.action_state import ActionFlowController

    service = FakeGraphService()
    pool = _HoldPool()
    controller = ActionFlowController(service, MagicMock(), thread_pool=pool)
    completed: list = []
    failed: list = []
    controller.assisted_search_completed.connect(completed.append)
    controller.assisted_search_failed.connect(failed.append)
    controller.start_assisted_search("token-a", "token-a")
    worker_a = pool.workers[0]
    controller.start_assisted_search("token-b", "token-b")
    worker_b = pool.workers[1]
    controller._assisted_search_done(
        worker_b,
        _search_payload(
            input_token="token-b",
            search_text="token-b",
            search_token=worker_b.token,
            generation=service.generation,
            tenant_id=service.session.tenant_id,
        ),
    )
    controller._assisted_search_error(worker_a, "stale failure")
    assert len(completed) == 1
    assert failed == []


def test_assisted_apply_surfaces_safe_value_error_message(qapp) -> None:
    from unittest.mock import MagicMock

    from mono365.graph.errors import GraphErrorDetails, GraphNotFoundError
    from tests.test_action_flow_controller import FakeGraphService, RunPool

    from mono365.ui.action_state import ActionFlowController

    service = FakeGraphService()
    service.users.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(status=404, code="Request_ResourceNotFound", message="missing")
    )
    controller = ActionFlowController(service, MagicMock(), thread_pool=RunPool())
    controller._plan = MagicMock()
    messages: list = []
    controller.preparation_failed.connect(messages.append)
    controller.apply_assisted_selection(
        "adel van",
        _adele().id,
        search_generation=service.generation,
        search_tenant_id=service.session.tenant_id,
    )
    qapp.processEvents()
    assert messages
    assert "no longer available" in messages[0]
    assert "unexpected internal error" not in messages[0].casefold()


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
