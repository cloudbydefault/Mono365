"""Distribution list pre-mutation gate."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation_gate import (
    run_distribution_group_delegation_gate,
)
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from tests.distribution_group_delegation_fakes import (
    dl_changes,
    dl_pair_map,
    group,
    seed_distribution_groups,
)
from tests.shared_mailbox_delegation_fakes import (
    GENERATION,
    TENANT,
    FakeExchange,
    FakeWorker,
    delegate,
)


def _scope(worker: FakeWorker):
    seed_distribution_groups(worker)
    prepared = build_distribution_group_delegation_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(group(),),
        delegates=(delegate(),),
        requested_by_pair=dl_pair_map((group(),), (delegate(),), dl_changes()),
    )
    assert prepared.scope is not None
    return prepared.scope


def test_gate_passes_when_state_unchanged() -> None:
    worker = FakeWorker()
    scope = _scope(worker)
    result = run_distribution_group_delegation_gate(
        scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is None
    assert result.scope is not None


def test_gate_blocks_tenant_mismatch() -> None:
    worker = FakeWorker()
    scope = _scope(worker)
    result = run_distribution_group_delegation_gate(
        scope,
        FakeExchange(worker),
        session_tenant_id="other",
        graph_generation=GENERATION,
    )
    assert result.block_message is not None
    assert "tenant" in result.block_message.casefold()


def test_gate_blocks_epoch_mismatch() -> None:
    worker = FakeWorker()
    scope = _scope(worker)
    exchange = FakeExchange(worker, epoch=99)
    result = run_distribution_group_delegation_gate(
        scope,
        exchange,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is not None


def test_gate_blocks_permission_drift() -> None:
    worker = FakeWorker()
    scope = _scope(worker)
    worker.send_as[group().exchange_identity.casefold()] = [
        delegate().exchange_identity
    ]
    result = run_distribution_group_delegation_gate(
        scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is not None
