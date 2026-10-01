"""Global pre-mutation gate for shared mailbox delegation."""

from __future__ import annotations

from mono365.actions.shared_mailbox_delegation import (
    GATE_BLOCK_MESSAGE,
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.shared_mailbox_delegation_execution import (
    execute_shared_mailbox_delegation_scope,
)
from mono365.actions.shared_mailbox_delegation_gate import run_shared_mailbox_delegation_gate
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
)
from mono365.actions.plan import TargetOutcome
from tests.shared_mailbox_delegation_fakes import (
    DEL_ID,
    EPOCH,
    GENERATION,
    MB_ID,
    TENANT,
    FakeClock,
    FakeExchange,
    FakeWorker,
    delegate,
    grant_changes,
    mailbox,
    pair_map,
    recipient_row,
    seed_standard,
)


def _frozen(worker: FakeWorker, changes=None):
    changes = changes or grant_changes(
        send_as=ExchangePermissionOperation.NO_CHANGE,
        behalf=ExchangePermissionOperation.NO_CHANGE,
    )
    mailboxes = (mailbox(),)
    delegates = (delegate(),)
    exchange = FakeExchange(worker)
    prepared = build_shared_mailbox_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=mailboxes,
        delegates=delegates,
        requested_by_pair=pair_map(mailboxes, delegates, changes),
    )
    assert prepared.scope is not None, prepared.block_message
    worker.mutation_calls.clear()
    return prepared.scope, exchange


def _zero_mutation(scope, exchange) -> None:
    clock = FakeClock()
    results = execute_shared_mailbox_delegation_scope(
        scope,
        exchange,
        session_tenant_id=scope.tenant_id,
        graph_generation=scope.graph_generation,
        sleep=clock.sleep,
        clock=clock,
    )
    assert exchange.worker_client().mutation_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)
    assert GATE_BLOCK_MESSAGE in (results[0].safe_error or "")


def test_gate_graph_tenant_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    results = execute_shared_mailbox_delegation_scope(
        scope,
        exchange,
        session_tenant_id="other-tenant",
        graph_generation=GENERATION,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert worker.mutation_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_gate_graph_generation_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    results = execute_shared_mailbox_delegation_scope(
        scope,
        exchange,
        session_tenant_id=TENANT,
        graph_generation=GENERATION + 1,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert worker.mutation_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_gate_exchange_epoch_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    exchange.lifecycle_epoch = EPOCH + 1
    _zero_mutation(scope, exchange)


def test_gate_exchange_disconnect_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    exchange.connected = False
    _zero_mutation(scope, exchange)


def test_gate_exchange_tenant_binding_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    exchange.tenant = "other-tenant"
    _zero_mutation(scope, exchange)


def test_gate_mailbox_no_longer_shared_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    worker.recipients[MB_ID.casefold()]["recipient_type_details"] = "UserMailbox"
    _zero_mutation(scope, exchange)


def test_gate_mailbox_exchange_identity_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    worker.recipients[MB_ID.casefold()] = recipient_row(
        identity="other-mb", object_id="other-mb-guid"
    )
    _zero_mutation(scope, exchange)


def test_gate_mailbox_identity_evidence_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    worker.recipients[MB_ID.casefold()]["primary_smtp_address"] = "changed@contoso.com"
    _zero_mutation(scope, exchange)


def test_gate_delegate_different_exchange_recipient_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    worker.recipients[DEL_ID.casefold()] = recipient_row(
        identity="other@contoso.com",
        display_name="Other",
        smtp="other@contoso.com",
        object_id="other-user",
        recipient_type="UserMailbox",
    )
    _zero_mutation(scope, exchange)


def test_gate_delegate_object_id_mismatch_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    worker.recipients[DEL_ID.casefold()]["external_directory_object_id"] = "mismatched"
    _zero_mutation(scope, exchange)


def test_gate_full_access_state_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    worker.full_access[MB_ID] = [DEL_ID]
    _zero_mutation(scope, exchange)


def test_gate_send_as_state_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    changes = grant_changes(
        full=ExchangePermissionOperation.NO_CHANGE,
        send_as=ExchangePermissionOperation.GRANT,
        behalf=ExchangePermissionOperation.NO_CHANGE,
    )
    scope, exchange = _frozen(worker, changes=changes)
    worker.send_as[MB_ID] = [DEL_ID]
    _zero_mutation(scope, exchange)


def test_gate_send_on_behalf_state_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    changes = grant_changes(
        full=ExchangePermissionOperation.NO_CHANGE,
        send_as=ExchangePermissionOperation.NO_CHANGE,
        behalf=ExchangePermissionOperation.GRANT,
    )
    scope, exchange = _frozen(worker, changes=changes)
    worker.send_on_behalf[MB_ID] = [DEL_ID]
    _zero_mutation(scope, exchange)


def test_gate_requested_mutation_set_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    original = scope.mutations[0]
    drifted = type(scope)(
        tenant_id=scope.tenant_id,
        graph_generation=scope.graph_generation,
        exchange_epoch=scope.exchange_epoch,
        resource_kind=scope.resource_kind,
        targets=scope.targets,
        mutations=(
            type(original)(
                mailbox=original.mailbox,
                delegate=original.delegate,
                permission=ExchangePermissionKind.SEND_AS,
                operation=ExchangePermissionOperation.GRANT,
                auto_mapping=False,
            ),
        ),
    )
    _zero_mutation(drifted, exchange)


def test_gate_target_count_change_zero_mutation() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    drifted = type(scope)(
        tenant_id=scope.tenant_id,
        graph_generation=scope.graph_generation,
        exchange_epoch=scope.exchange_epoch,
        resource_kind=scope.resource_kind,
        targets=(),
        mutations=scope.mutations,
    )
    _zero_mutation(drifted, exchange)


def test_gate_unchanged_exact_scope_passes() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    scope, exchange = _frozen(worker)
    result = run_shared_mailbox_delegation_gate(
        scope,
        exchange,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is None
    assert result.scope is not None
    assert worker.mutation_calls == []
