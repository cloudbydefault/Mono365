"""Frozen Exchange session / TOCTOU epoch binding for SMB and DL delegation."""

from __future__ import annotations

from unittest.mock import patch

from mono365.actions.distribution_group_delegation_execution import (
    execute_distribution_group_delegation_scope,
)
from mono365.actions.distribution_group_delegation_gate import (
    DistributionGroupGateResult,
    run_distribution_group_delegation_gate,
)
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.actions.operations_distribution_group_permissions import (
    execute_distribution_group_permission_mutation,
)
from mono365.actions.operations_shared_mailbox_permissions import (
    execute_shared_mailbox_permission_mutation,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    SESSION_CHANGED_AFTER_MUTATION,
    SESSION_CHANGED_BEFORE_MUTATION,
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.shared_mailbox_delegation_execution import (
    execute_shared_mailbox_delegation_scope,
)
from mono365.actions.shared_mailbox_delegation_gate import (
    SharedMailboxGateResult,
    run_shared_mailbox_delegation_gate,
)
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
)
from tests.distribution_group_delegation_fakes import (
    DL_ID,
    MESG_ID,
    dl_changes,
    dl_mutation,
    dl_pair_map,
    group,
    seed_distribution_groups,
)
from tests.shared_mailbox_delegation_fakes import (
    GENERATION,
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

FROZEN_EPOCH = 10
NEXT_EPOCH = 11
_MUTATION_OPS = {
    "grant_mailbox_full_access",
    "remove_mailbox_full_access",
    "grant_recipient_send_as",
    "remove_recipient_send_as",
    "grant_mailbox_send_on_behalf",
    "remove_mailbox_send_on_behalf",
    "grant_distribution_group_send_on_behalf",
    "remove_distribution_group_send_on_behalf",
}


def _bump_on_operation(exchange: FakeExchange, operation: str, new_epoch: int = NEXT_EPOCH):
    worker = exchange.worker_client()
    original = worker.request
    bumped = {"done": False}

    def request(op, arguments=None, timeout_s=None):
        result = original(op, arguments, timeout_s)
        if not bumped["done"] and op == operation:
            exchange.lifecycle_epoch = new_epoch
            bumped["done"] = True
        return result

    worker.request = request


def _bump_after_mutation(exchange: FakeExchange, new_epoch: int = NEXT_EPOCH):
    worker = exchange.worker_client()
    original = worker.request

    def request(op, arguments=None, timeout_s=None):
        result = original(op, arguments, timeout_s)
        if op in _MUTATION_OPS:
            exchange.lifecycle_epoch = new_epoch
        return result

    worker.request = request


def _smb_prepared(*, epoch: int = FROZEN_EPOCH, auto_apply: bool = False, changes=None):
    worker = FakeWorker()
    seed_standard(worker)
    worker.auto_apply = auto_apply
    exchange = FakeExchange(worker, epoch=epoch)
    prepared = build_shared_mailbox_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=(mailbox(),),
        delegates=(delegate(),),
        requested_by_pair=pair_map(
            (mailbox(),),
            (delegate(),),
            changes or grant_changes(),
        ),
    )
    assert prepared.scope is not None
    worker.mutation_calls.clear()
    return prepared.scope, exchange, worker


def _dl_prepared(*, epoch: int = FROZEN_EPOCH, auto_apply: bool = False, groups=None):
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.auto_apply = auto_apply
    exchange = FakeExchange(worker, epoch=epoch)
    selected = groups or (group(),)
    prepared = build_distribution_group_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=selected,
        delegates=(delegate(),),
        requested_by_pair=dl_pair_map(selected, (delegate(),), dl_changes()),
    )
    assert prepared.scope is not None
    worker.mutation_calls.clear()
    return prepared.scope, exchange, worker


def test_smb_gate_blocks_when_epoch_changes_during_revalidation() -> None:
    scope, exchange, worker = _smb_prepared()
    _bump_on_operation(exchange, "get_recipient")
    result = run_shared_mailbox_delegation_gate(
        scope,
        exchange,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is not None
    assert result.scope is None
    assert worker.mutation_calls == []
    assert exchange.lifecycle_epoch == NEXT_EPOCH
    assert scope.exchange_epoch == FROZEN_EPOCH


def test_dl_gate_blocks_when_epoch_changes_during_revalidation() -> None:
    scope, exchange, worker = _dl_prepared()
    _bump_on_operation(exchange, "get_distribution_group")
    result = run_distribution_group_delegation_gate(
        scope,
        exchange,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is not None
    assert result.scope is None
    assert worker.mutation_calls == []
    assert exchange.lifecycle_epoch == NEXT_EPOCH
    assert scope.exchange_epoch == FROZEN_EPOCH


def test_smb_epoch_change_before_first_mutation_blocks_and_skips() -> None:
    scope, exchange, worker = _smb_prepared(auto_apply=True)
    with patch(
        "mono365.actions.shared_mailbox_delegation_execution.run_shared_mailbox_delegation_gate",
        return_value=SharedMailboxGateResult(None, scope=scope),
    ):
        exchange.lifecycle_epoch = NEXT_EPOCH
        results = execute_shared_mailbox_delegation_scope(
            scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=FakeClock().sleep,
            clock=FakeClock(),
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    assert SESSION_CHANGED_BEFORE_MUTATION in (results[0].safe_error or "")
    assert all(row.outcome is TargetOutcome.SKIPPED for row in results[1:])
    assert worker.mutation_calls == []


def test_dl_epoch_change_before_first_mutation_blocks_and_skips() -> None:
    scope, exchange, worker = _dl_prepared(auto_apply=True)
    with patch(
        "mono365.actions.distribution_group_delegation_execution.run_distribution_group_delegation_gate",
        return_value=DistributionGroupGateResult(None, scope=scope),
    ):
        exchange.lifecycle_epoch = NEXT_EPOCH
        results = execute_distribution_group_delegation_scope(
            scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=FakeClock().sleep,
            clock=FakeClock(),
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    assert SESSION_CHANGED_BEFORE_MUTATION in (results[0].safe_error or "")
    assert all(row.outcome is TargetOutcome.SKIPPED for row in results[1:])
    assert worker.mutation_calls == []


def test_smb_epoch_change_between_mutations() -> None:
    scope, exchange, worker = _smb_prepared(auto_apply=True)
    calls = {"n": 0}
    original = execute_shared_mailbox_permission_mutation

    def wrapped(*args, **kwargs):
        if calls["n"] >= 1:
            exchange.lifecycle_epoch = NEXT_EPOCH
        calls["n"] += 1
        return original(*args, **kwargs)

    with patch(
        "mono365.actions.shared_mailbox_delegation_execution.execute_shared_mailbox_permission_mutation",
        wrapped,
    ):
        results = execute_shared_mailbox_delegation_scope(
            scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=FakeClock().sleep,
            clock=FakeClock(),
        )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    assert results[1].outcome is TargetOutcome.BLOCKED
    assert all(row.outcome is TargetOutcome.SKIPPED for row in results[2:])
    assert [call[0] for call in worker.mutation_calls] == ["grant_mailbox_full_access"]


def test_dl_epoch_change_between_mutations() -> None:
    mesg = group(
        identity=MESG_ID,
        name="MESG_TEST_MONO365",
        smtp="mesg_test@contoso.com",
        object_id="mesg-guid",
        recipient_type="MailUniversalSecurityGroup",
        alias="mesg_test",
    )
    scope, exchange, worker = _dl_prepared(auto_apply=True, groups=(group(), mesg))
    assert len(scope.mutations) >= 3
    calls = {"n": 0}
    original = execute_distribution_group_permission_mutation

    def wrapped(*args, **kwargs):
        if calls["n"] >= 1:
            exchange.lifecycle_epoch = NEXT_EPOCH
        calls["n"] += 1
        return original(*args, **kwargs)

    with patch(
        "mono365.actions.distribution_group_delegation_execution.execute_distribution_group_permission_mutation",
        wrapped,
    ):
        results = execute_distribution_group_delegation_scope(
            scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=FakeClock().sleep,
            clock=FakeClock(),
        )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    assert results[1].outcome is TargetOutcome.BLOCKED
    assert all(row.outcome is TargetOutcome.SKIPPED for row in results[2:])
    assert len(worker.mutation_calls) == 1


def test_smb_epoch_change_after_mutation_before_verify() -> None:
    scope, exchange, worker = _smb_prepared(auto_apply=True)
    item = mutation(ExchangePermissionKind.FULL_ACCESS, ExchangePermissionOperation.GRANT)
    _bump_after_mutation(exchange)
    result = execute_shared_mailbox_permission_mutation(
        action_target_for(item),
        item,
        exchange,
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=FROZEN_EPOCH,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert result.result.verification is VerificationState.UNCERTAIN
    assert result.systemic_stop is True
    assert SESSION_CHANGED_AFTER_MUTATION in (result.result.safe_error or "")
    assert result.result.verification is not VerificationState.VERIFIED_SUCCESS
    assert result.result.verification is not VerificationState.ACKNOWLEDGED_DELAYED
    assert len(worker.mutation_calls) == 1


def test_dl_epoch_change_after_mutation_before_verify() -> None:
    _scope, exchange, worker = _dl_prepared(auto_apply=True)
    item = dl_mutation(ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT)
    _bump_after_mutation(exchange)
    from mono365.actions.distribution_group_delegation_execution import (
        _target_for_mutation,
    )

    result = execute_distribution_group_permission_mutation(
        _target_for_mutation(item),
        item,
        exchange,
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=FROZEN_EPOCH,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert result.result.verification is VerificationState.UNCERTAIN
    assert result.systemic_stop is True
    assert SESSION_CHANGED_AFTER_MUTATION in (result.result.safe_error or "")


def test_smb_epoch_change_during_verify_poll() -> None:
    scope, exchange, worker = _smb_prepared(auto_apply=False)
    clock = FakeClock()

    def sleep(seconds: float) -> None:
        exchange.lifecycle_epoch = NEXT_EPOCH
        clock.sleep(seconds)

    with patch(
        "mono365.actions.shared_mailbox_delegation_execution.run_shared_mailbox_delegation_gate",
        return_value=SharedMailboxGateResult(None, scope=scope),
    ):
        results = execute_shared_mailbox_delegation_scope(
            scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=sleep,
            clock=clock,
        )
    assert results[0].outcome is TargetOutcome.UNCERTAIN
    assert results[0].verification is VerificationState.UNCERTAIN
    assert all(row.outcome is TargetOutcome.SKIPPED for row in results[1:])
    assert SESSION_CHANGED_AFTER_MUTATION in (results[0].safe_error or "")
    assert [call[0] for call in worker.mutation_calls] == ["grant_mailbox_full_access"]


def test_dl_epoch_change_during_verify_poll() -> None:
    scope, exchange, worker = _dl_prepared(auto_apply=False)
    clock = FakeClock()

    def sleep(seconds: float) -> None:
        exchange.lifecycle_epoch = NEXT_EPOCH
        clock.sleep(seconds)

    with patch(
        "mono365.actions.distribution_group_delegation_execution.run_distribution_group_delegation_gate",
        return_value=DistributionGroupGateResult(None, scope=scope),
    ):
        results = execute_distribution_group_delegation_scope(
            scope,
            exchange,
            session_tenant_id=TENANT,
            graph_generation=GENERATION,
            sleep=sleep,
            clock=clock,
        )
    assert results[0].outcome is TargetOutcome.UNCERTAIN
    assert results[0].verification is VerificationState.UNCERTAIN
    assert all(row.outcome is TargetOutcome.SKIPPED for row in results[1:])
    assert [call[0] for call in worker.mutation_calls] == ["grant_recipient_send_as"]


def test_smb_ambiguity_epoch_change_does_not_reread() -> None:
    scope, exchange, worker = _smb_prepared()
    worker.failures["grant_mailbox_full_access"] = ambiguous()
    worker.full_access[mailbox().exchange_identity.casefold()] = [
        delegate().exchange_identity
    ]
    _bump_after_mutation(exchange)
    item = mutation(ExchangePermissionKind.FULL_ACCESS, ExchangePermissionOperation.GRANT)
    result = execute_shared_mailbox_permission_mutation(
        action_target_for(item),
        item,
        exchange,
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=FROZEN_EPOCH,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert result.result.verification is VerificationState.UNCERTAIN
    assert result.systemic_stop is True
    assert SESSION_CHANGED_AFTER_MUTATION in (result.result.safe_error or "")
    grant_index = next(
        i
        for i, item in enumerate(worker.calls)
        if item[0] == "grant_mailbox_full_access"
    )
    assert not any(
        op == "get_mailbox_full_access_permissions"
        for op, _args in worker.calls[grant_index + 1 :]
    )


def test_dl_ambiguity_epoch_change_does_not_reread() -> None:
    _scope, exchange, worker = _dl_prepared()
    worker.failures["grant_recipient_send_as"] = ambiguous()
    worker.send_as[DL_ID.casefold()] = [delegate().exchange_identity]
    _bump_after_mutation(exchange)
    item = dl_mutation(ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT)
    from mono365.actions.distribution_group_delegation_execution import (
        _target_for_mutation,
    )

    result = execute_distribution_group_permission_mutation(
        _target_for_mutation(item),
        item,
        exchange,
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=FROZEN_EPOCH,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert result.result.verification is VerificationState.UNCERTAIN
    assert result.systemic_stop is True
    grant_index = next(
        i for i, item in enumerate(worker.calls) if item[0] == "grant_recipient_send_as"
    )
    assert not any(
        op == "get_recipient_send_as_permissions"
        for op, _args in worker.calls[grant_index + 1 :]
    )


def test_smb_same_epoch_grant_still_verifies() -> None:
    _scope, exchange, worker = _smb_prepared(auto_apply=True)
    item = mutation(ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT)
    result = execute_shared_mailbox_permission_mutation(
        action_target_for(item),
        item,
        exchange,
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=FROZEN_EPOCH,
        sleep=FakeClock().sleep,
        clock=FakeClock(),
    )
    assert result.result.outcome is TargetOutcome.SUCCEEDED
    assert result.result.verification is VerificationState.VERIFIED_SUCCESS
    assert result.systemic_stop is False


def test_dl_same_epoch_send_as_and_behalf_still_verify() -> None:
    from mono365.actions.distribution_group_delegation_execution import (
        _target_for_mutation,
    )

    _scope, exchange, worker = _dl_prepared(auto_apply=True)
    for kind, op in (
        (ExchangePermissionKind.SEND_AS, "grant_recipient_send_as"),
        (ExchangePermissionKind.SEND_ON_BEHALF, "grant_distribution_group_send_on_behalf"),
    ):
        worker.mutation_calls.clear()
        item = dl_mutation(kind, ExchangePermissionOperation.GRANT)
        result = execute_distribution_group_permission_mutation(
            _target_for_mutation(item),
            item,
            exchange,
            frozen_tenant_id=TENANT,
            frozen_exchange_epoch=FROZEN_EPOCH,
            sleep=FakeClock().sleep,
            clock=FakeClock(),
        )
        assert result.result.verification is VerificationState.VERIFIED_SUCCESS
        assert worker.mutation_calls[0][0] == op
