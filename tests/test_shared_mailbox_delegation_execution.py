"""Verification, no-retry, and systemic-stop execution."""

from __future__ import annotations

from mono365.actions.operations_shared_mailbox_permissions import (
    execute_shared_mailbox_permission_mutation,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.shared_mailbox_delegation_execution import (
    execute_shared_mailbox_delegation_scope,
)
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
)
from tests.shared_mailbox_delegation_fakes import (
    DEL_ID,
    EPOCH,
    GENERATION,
    MB_ID,
    TENANT,
    FakeClock,
    FakeExchange,
    FakeWorker,
    action_target_for,
    ambiguous,
    delegate,
    grant_changes,
    mailbox,
    mutation,
    pair_map,
    seed_standard,
)

_KINDS = (
    ExchangePermissionKind.FULL_ACCESS,
    ExchangePermissionKind.SEND_AS,
    ExchangePermissionKind.SEND_ON_BEHALF,
)
_GRANT_OPS = {
    ExchangePermissionKind.FULL_ACCESS: "grant_mailbox_full_access",
    ExchangePermissionKind.SEND_AS: "grant_recipient_send_as",
    ExchangePermissionKind.SEND_ON_BEHALF: "grant_mailbox_send_on_behalf",
}
_STORES = {
    ExchangePermissionKind.FULL_ACCESS: "full_access",
    ExchangePermissionKind.SEND_AS: "send_as",
    ExchangePermissionKind.SEND_ON_BEHALF: "send_on_behalf",
}


def _run(kind: ExchangePermissionKind, worker: FakeWorker):
    item = mutation(kind, ExchangePermissionOperation.GRANT, auto_mapping=True)
    exchange = FakeExchange(worker)
    clock = FakeClock()
    return execute_shared_mailbox_permission_mutation(
        action_target_for(item),
        item,
        exchange,
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )


def test_verified_success_when_desired_state_visible() -> None:
    for kind in _KINDS:
        worker = FakeWorker()
        seed_standard(worker)
        worker.auto_apply = True
        result = _run(kind, worker)
        assert result.result.outcome is TargetOutcome.SUCCEEDED
        assert result.result.verification is VerificationState.VERIFIED_SUCCESS
        assert worker.mutation_calls == [(_GRANT_OPS[kind], worker.mutation_calls[0][1])]


def test_acknowledged_delayed_when_old_state_persists() -> None:
    for kind in _KINDS:
        worker = FakeWorker()
        seed_standard(worker)
        result = _run(kind, worker)
        assert result.result.outcome is TargetOutcome.SUCCEEDED
        assert result.result.verification is VerificationState.ACKNOWLEDGED_DELAYED
        assert len(worker.mutation_calls) == 1


def test_uncertain_when_verification_read_unreadable() -> None:
    for kind in _KINDS:
        worker = FakeWorker()
        seed_standard(worker)
        read_op = {
            ExchangePermissionKind.FULL_ACCESS: "get_mailbox_full_access_permissions",
            ExchangePermissionKind.SEND_AS: "get_recipient_send_as_permissions",
            ExchangePermissionKind.SEND_ON_BEHALF: "get_mailbox_send_on_behalf_permissions",
        }[kind]
        from mono365.exchange.models import ExchangeWorkerResponse

        worker.failures[read_op] = ExchangeWorkerResponse(
            "r", False, error_message="read unavailable"
        )
        result = _run(kind, worker)
        assert result.result.outcome is TargetOutcome.UNCERTAIN
        assert result.result.verification is VerificationState.UNCERTAIN
        assert result.systemic_stop is True
        assert len(worker.mutation_calls) == 1


def test_ambiguous_transport_desired_state_verified() -> None:
    for kind in _KINDS:
        worker = FakeWorker()
        seed_standard(worker)
        worker.failures[_GRANT_OPS[kind]] = ambiguous()
        getattr(worker, _STORES[kind])[MB_ID] = [DEL_ID]
        result = _run(kind, worker)
        assert result.result.verification is VerificationState.VERIFIED_SUCCESS
        assert result.systemic_stop is True
        assert len(worker.mutation_calls) == 1


def test_ambiguous_transport_old_state_uncertain() -> None:
    for kind in _KINDS:
        worker = FakeWorker()
        seed_standard(worker)
        worker.failures[_GRANT_OPS[kind]] = ambiguous()
        result = _run(kind, worker)
        assert result.result.outcome is TargetOutcome.UNCERTAIN
        assert result.result.verification is VerificationState.UNCERTAIN
        assert len(worker.mutation_calls) == 1


def test_ambiguous_transport_read_unavailable_uncertain() -> None:
    for kind in _KINDS:
        worker = FakeWorker()
        seed_standard(worker)
        worker.failures[_GRANT_OPS[kind]] = ambiguous()
        read_op = {
            ExchangePermissionKind.FULL_ACCESS: "get_mailbox_full_access_permissions",
            ExchangePermissionKind.SEND_AS: "get_recipient_send_as_permissions",
            ExchangePermissionKind.SEND_ON_BEHALF: "get_mailbox_send_on_behalf_permissions",
        }[kind]
        from mono365.exchange.models import ExchangeWorkerResponse

        worker.failures[read_op] = ExchangeWorkerResponse(
            "r", False, error_message="read unavailable"
        )
        result = _run(kind, worker)
        assert result.result.verification is VerificationState.UNCERTAIN
        assert len(worker.mutation_calls) == 1


def test_no_mutation_retry() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.failures["grant_mailbox_full_access"] = ambiguous()
    result = _run(ExchangePermissionKind.FULL_ACCESS, worker)
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert [call[0] for call in worker.mutation_calls] == ["grant_mailbox_full_access"]


def test_systemic_stop_skips_later_mutations() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    changes = grant_changes()
    exchange = FakeExchange(worker)
    prepared = build_shared_mailbox_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=(mailbox(),),
        delegates=(delegate(),),
        requested_by_pair=pair_map((mailbox(),), (delegate(),), changes),
    )
    assert prepared.scope is not None
    worker.mutation_calls.clear()
    worker.failures["grant_mailbox_full_access"] = ambiguous()
    clock = FakeClock()
    results = execute_shared_mailbox_delegation_scope(
        prepared.scope,
        exchange,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert [row.outcome for row in results] == [
        TargetOutcome.UNCERTAIN,
        TargetOutcome.SKIPPED,
        TargetOutcome.SKIPPED,
    ]
    assert [call[0] for call in worker.mutation_calls] == ["grant_mailbox_full_access"]


def test_systemic_stop_after_ambiguous_verified_success() -> None:
    from unittest.mock import patch

    from mono365.actions.shared_mailbox_delegation_gate import SharedMailboxGateResult

    worker = FakeWorker()
    seed_standard(worker)
    changes = grant_changes()
    exchange = FakeExchange(worker)
    prepared = build_shared_mailbox_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=(mailbox(),),
        delegates=(delegate(),),
        requested_by_pair=pair_map((mailbox(),), (delegate(),), changes),
    )
    assert prepared.scope is not None
    worker.mutation_calls.clear()
    worker.failures["grant_mailbox_full_access"] = ambiguous()
    worker.full_access[MB_ID] = [DEL_ID]
    clock = FakeClock()
    with patch(
        "mono365.actions.shared_mailbox_delegation_execution.run_shared_mailbox_delegation_gate",
        return_value=SharedMailboxGateResult(None, scope=prepared.scope),
    ):
        results = execute_shared_mailbox_delegation_scope(
            prepared.scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=clock.sleep,
            clock=clock,
        )
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    assert results[1].outcome is TargetOutcome.SKIPPED
    assert results[2].outcome is TargetOutcome.SKIPPED
    assert [call[0] for call in worker.mutation_calls] == ["grant_mailbox_full_access"]
