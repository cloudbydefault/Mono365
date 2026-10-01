"""Manage group memberships Exchange execution matrix."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
)
from mono365.actions.group_membership_management_execution import (
    execute_manage_group_memberships_scope,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.models import ExchangeGroupSnapshot
from tests.group_membership_management_helpers import (
    TENANT,
    USER1,
    action_target,
    bypass_global_gate,
    patch_graph_metadata,
    static_group,
    users_for,
)

_EX = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
_SMTP = "dl@contoso.com"
_CANON = "canonical-dl@contoso.com"
_ADD = "mono365.actions.operations_group_membership_exchange"
_REM = "mono365.actions.operations_offboarding_exchange"


def _snapshot(**overrides) -> ExchangeGroupSnapshot:
    base = {
        "identity": _CANON,
        "display_name": "DL",
        "primary_smtp_address": _SMTP,
        "recipient_type_details": "MailUniversalDistributionGroup",
        "is_dynamic": False,
        "external_directory_object_id": _EX,
        "is_dir_synced": False,
    }
    base.update(overrides)
    return ExchangeGroupSnapshot(**base)


def _exchange_add_item(**kwargs) -> GroupMembershipManagementItem:
    return GroupMembershipManagementItem(
        change_kind=GroupMembershipChangeKind.ADD,
        group_id=kwargs.get("group_id", _EX),
        display_name="DL",
        status_label="Distribution",
        backend=GroupMembershipBackend.EXCHANGE,
        exchange_group_kind=kwargs.get("kind", ExchangeGroupKind.DISTRIBUTION),
        exchange_primary_smtp=kwargs.get("smtp", _SMTP),
        exchange_canonical_identity=kwargs.get("canonical", _CANON),
    )


def _exchange_remove_item(**kwargs) -> GroupMembershipManagementItem:
    return GroupMembershipManagementItem(
        change_kind=GroupMembershipChangeKind.REMOVE,
        group_id=kwargs.get("group_id", _EX),
        display_name="DL",
        status_label="Distribution",
        backend=GroupMembershipBackend.EXCHANGE,
        exchange_group_kind=kwargs.get("kind", ExchangeGroupKind.DISTRIBUTION),
        exchange_primary_smtp=kwargs.get("smtp", _SMTP),
        exchange_canonical_identity=kwargs.get("canonical", _CANON),
    )


def _scope_add(item: GroupMembershipManagementItem) -> GroupMembershipManagementScope:
    return GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "Stale", "live-upn@contoso.com"),),
        add_items=(item,),
        remove_items=(),
    )


def _scope_remove(item: GroupMembershipManagementItem) -> GroupMembershipManagementScope:
    return GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "Stale", "live-upn@contoso.com"),),
        add_items=(),
        remove_items=(item,),
    )


def _exchange_classified(group_id: str = _EX):
    return classify_group(
        {
            "id": group_id,
            "displayName": "DL",
            "groupTypes": [],
            "securityEnabled": False,
            "mailEnabled": True,
            "onPremisesSyncEnabled": False,
            "mail": _SMTP,
        }
    )


def _run_add(scope, exchange, monkeypatch, **gate_patches) -> tuple:
    bypass_global_gate(monkeypatch)
    classified = _exchange_classified()
    patch_graph_metadata(monkeypatch, classified)
    for key, value in gate_patches.items():
        monkeypatch.setattr(key, value)
    return execute_manage_group_memberships_scope(
        (action_target(USER1, "Stale"),),
        scope,
        MagicMock(),
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
        exchange=exchange,
    )


@pytest.fixture(autouse=True)
def _fast_poll(monkeypatch) -> None:
    monkeypatch.setattr(f"{_ADD}.poll_until", lambda predicate, **kwargs: predicate())
    monkeypatch.setattr(f"{_REM}.poll_until", lambda predicate, **kwargs: predicate())


def test_exchange_add_disconnected(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = False
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_add_wrong_tenant(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = False
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_add_identity_mismatch(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(external_directory_object_id="wrong"),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_add_kind_mismatch(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(
            recipient_type_details="MailUniversalSecurityGroup"
        ),
    )
    item = _exchange_add_item(kind=ExchangeGroupKind.DISTRIBUTION)
    results = _run_add(_scope_add(item), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_add_dynamic(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(is_dynamic=True),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_add_dir_synced(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(is_dir_synced=True),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_add_already_member_no_change(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_ADD}.fetch_distribution_group_members", lambda *_a, **_k: ())
    monkeypatch.setattr(f"{_ADD}.member_list_contains_user", lambda *_a, **_k: True)
    add = MagicMock()
    monkeypatch.setattr(f"{_ADD}.add_distribution_group_member", add)
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    add.assert_not_called()


def test_exchange_add_success_verified(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_ADD}.fetch_distribution_group_members", lambda *_a, **_k: ())
    membership_states = iter([False, True])
    monkeypatch.setattr(
        f"{_ADD}.member_list_contains_user",
        lambda *_a, **_k: next(membership_states, True),
    )
    add = MagicMock()
    monkeypatch.setattr(f"{_ADD}.add_distribution_group_member", add)
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    add.assert_called_once()


def test_exchange_add_verification_failed(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    states = iter([False, False])
    monkeypatch.setattr(
        f"{_ADD}.member_list_contains_user",
        lambda *_a, **_k: next(states, False),
    )
    monkeypatch.setattr(f"{_ADD}.add_distribution_group_member", MagicMock())
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].verification is VerificationState.VERIFICATION_FAILED


def test_exchange_add_verification_read_failure_uncertain(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    member_reads = iter([False, False])
    monkeypatch.setattr(
        f"{_ADD}.member_list_contains_user",
        lambda *_a, **_k: next(member_reads, False),
    )
    monkeypatch.setattr(f"{_ADD}.add_distribution_group_member", MagicMock())
    member_fetches = {"count": 0}

    def fetch_members(*_a, **_k):
        member_fetches["count"] += 1
        if member_fetches["count"] > 1:
            raise ExchangeError("read fail")
        return ()

    monkeypatch.setattr(f"{_ADD}.fetch_distribution_group_members", fetch_members)
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.UNCERTAIN


def test_exchange_add_ambiguous_present_verified(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    membership_states = iter([False, True, True])
    monkeypatch.setattr(
        f"{_ADD}.member_list_contains_user",
        lambda *_a, **_k: next(membership_states, True),
    )
    monkeypatch.setattr(
        f"{_ADD}.add_distribution_group_member",
        lambda *_a, **_k: (_ for _ in ()).throw(
            ExchangeError("maybe", ambiguity=True)
        ),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS


def test_exchange_add_ambiguous_absent_uncertain(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_ADD}.member_list_contains_user", lambda *_a, **_k: False)
    monkeypatch.setattr(
        f"{_ADD}.add_distribution_group_member",
        lambda *_a, **_k: (_ for _ in ()).throw(
            ExchangeError("maybe", ambiguity=True)
        ),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome in {
        TargetOutcome.UNCERTAIN,
        TargetOutcome.SUCCEEDED,
    }
    assert results[0].verification in {
        VerificationState.UNCERTAIN,
        VerificationState.VERIFICATION_FAILED,
    }


def test_exchange_add_rbac_failed(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_ADD}.member_list_contains_user", lambda *_a, **_k: False)
    monkeypatch.setattr(
        f"{_ADD}.add_distribution_group_member",
        lambda *_a, **_k: (_ for _ in ()).throw(ExchangePermissionError("denied")),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.FAILED


def test_exchange_add_deterministic_failed(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_ADD}.member_list_contains_user", lambda *_a, **_k: False)
    monkeypatch.setattr(
        f"{_ADD}.add_distribution_group_member",
        lambda *_a, **_k: (_ for _ in ()).throw(ExchangeError("failed")),
    )
    results = _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.FAILED


def test_exchange_add_uses_live_upn(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    membership_states = iter([False, True])
    monkeypatch.setattr(
        f"{_ADD}.member_list_contains_user",
        lambda *_a, **_k: next(membership_states, True),
    )
    captured: list[str] = []

    def capture_add(_worker, *, group_identity, member_identity):
        captured.append(member_identity)

    monkeypatch.setattr(f"{_ADD}.add_distribution_group_member", capture_add)
    _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    assert captured == ["aaaa@contoso.com"]


def test_exchange_add_uses_canonical_identity(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    seen: list[str] = []

    def fetch(_worker, identity):
        seen.append(identity)
        return _snapshot()

    monkeypatch.setattr(f"{_ADD}.fetch_distribution_group", fetch)
    monkeypatch.setattr(f"{_ADD}.member_list_contains_user", lambda *_a, **_k: True)
    item = _exchange_add_item(canonical=_CANON, smtp="other@contoso.com")
    _run_add(_scope_add(item), exchange, monkeypatch)
    assert seen[0] == _CANON


def test_exchange_remove_disconnected(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = False
    results = _run_add(_scope_remove(_exchange_remove_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_remove_wrong_tenant(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = False
    results = _run_add(_scope_remove(_exchange_remove_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_remove_identity_mismatch(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_REM}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(external_directory_object_id="wrong"),
    )
    results = _run_add(_scope_remove(_exchange_remove_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.BLOCKED


def test_exchange_remove_already_absent_no_change(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_REM}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_REM}.member_list_contains_user", lambda *_a, **_k: False)
    remove = MagicMock()
    monkeypatch.setattr(f"{_REM}.remove_distribution_group_member", remove)
    results = _run_add(_scope_remove(_exchange_remove_item()), exchange, monkeypatch)
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    remove.assert_not_called()


def test_exchange_remove_success_verified(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_REM}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    membership_states = iter([True, False])
    monkeypatch.setattr(
        f"{_REM}.member_list_contains_user",
        lambda *_a, **_k: next(membership_states, False),
    )
    remove = MagicMock()
    monkeypatch.setattr(f"{_REM}.remove_distribution_group_member", remove)
    results = _run_add(_scope_remove(_exchange_remove_item()), exchange, monkeypatch)
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    remove.assert_called_once()


def test_exchange_remove_never_calls_add(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_REM}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_REM}.member_list_contains_user", lambda *_a, **_k: False)
    add = MagicMock()
    monkeypatch.setattr(f"{_ADD}.add_distribution_group_member", add)
    _run_add(_scope_remove(_exchange_remove_item()), exchange, monkeypatch)
    add.assert_not_called()


def test_exchange_add_never_calls_remove(monkeypatch) -> None:
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        f"{_ADD}.fetch_distribution_group",
        lambda *_a, **_k: _snapshot(),
    )
    monkeypatch.setattr(f"{_ADD}.member_list_contains_user", lambda *_a, **_k: True)
    remove = MagicMock()
    monkeypatch.setattr(f"{_REM}.remove_distribution_group_member", remove)
    _run_add(_scope_add(_exchange_add_item()), exchange, monkeypatch)
    remove.assert_not_called()
