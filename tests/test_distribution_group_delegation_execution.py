"""Distribution list mutation verification and systemic stop."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation_execution import (
    execute_distribution_group_delegation_scope,
)
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.actions.operations_distribution_group_permissions import (
    execute_distribution_group_permission_mutation,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.exchange.models import ExchangeWorkerResponse
from tests.distribution_group_delegation_fakes import (
    DL_ID,
    dl_changes,
    dl_mutation,
    dl_pair_map,
    group,
    seed_distribution_groups,
)
from tests.shared_mailbox_delegation_fakes import (
    EPOCH,
    GENERATION,
    TENANT,
    FakeClock,
    FakeExchange,
    FakeWorker,
    ambiguous,
    delegate,
)


def _action_target(item):
    from mono365.actions.distribution_group_delegation_execution import (
        _target_for_mutation,
    )

    return _target_for_mutation(item)


def test_send_as_grant_verified() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.auto_apply = True
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.outcome is TargetOutcome.SUCCEEDED
    assert result.result.verification is VerificationState.VERIFIED_SUCCESS


def test_send_as_removal_verified() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.send_as[DL_ID.casefold()] = [delegate().exchange_identity]
    worker.auto_apply = True
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.REMOVE
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.outcome is TargetOutcome.SUCCEEDED


def test_send_on_behalf_grant_verified() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.auto_apply = True
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_ON_BEHALF, ExchangePermissionOperation.GRANT
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.verification is VerificationState.VERIFIED_SUCCESS
    assert worker.mutation_calls[0][0] == "grant_distribution_group_send_on_behalf"


def test_send_on_behalf_removal_verified() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.send_on_behalf[DL_ID.casefold()] = [delegate().exchange_identity]
    worker.auto_apply = True
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_ON_BEHALF, ExchangePermissionOperation.REMOVE
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.outcome is TargetOutcome.SUCCEEDED


def test_verification_failure_when_reread_unavailable() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.failures["verify_recipient_send_as_permission"] = ExchangeWorkerResponse(
        "r", False, error_message="read unavailable"
    )
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT
    )
    clock = FakeClock()
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert result.result.verification is VerificationState.UNCERTAIN
    assert result.systemic_stop is True


def test_mutation_acknowledged_but_state_never_changes_is_not_success() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.outcome is TargetOutcome.UNCERTAIN
    assert result.result.verification is VerificationState.ACKNOWLEDGED_DELAYED
    assert "could not verify" in (result.result.safe_error or "").casefold()


def test_delayed_real_success_becomes_verified() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.apply_grant_on_verify_poll = 2
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.outcome is TargetOutcome.SUCCEEDED
    assert result.result.verification is VerificationState.VERIFIED_SUCCESS


def test_ambiguous_mutation_resolved_by_reread() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.failures["grant_recipient_send_as"] = ambiguous()
    worker.send_as[DL_ID.casefold()] = [delegate().exchange_identity]
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT
    )
    result = execute_distribution_group_permission_mutation(
        _action_target(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=lambda _s: None,
        clock=FakeClock(),
    )
    assert result.result.outcome is TargetOutcome.SUCCEEDED
    assert result.systemic_stop is True


def test_systemic_error_stops_later_mutations() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.failures["grant_recipient_send_as"] = ambiguous()
    prepared = build_distribution_group_delegation_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(group(),),
        delegates=(delegate(),),
        requested_by_pair=dl_pair_map((group(),), (delegate(),), dl_changes()),
    )
    assert prepared.scope is not None
    results = execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=lambda _s: None,
        clock=FakeClock(),
    )
    outcomes = [item.outcome for item in results]
    assert TargetOutcome.SKIPPED in outcomes or TargetOutcome.UNCERTAIN in outcomes
