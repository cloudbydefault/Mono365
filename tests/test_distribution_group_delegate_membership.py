"""DL optional delegate membership alongside delegation (v0.22.2)."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation_execution import (
    execute_distribution_group_delegation_scope,
)
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.actions.plan import ActionStatus, TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.engine import _aggregate_plan_status
from tests.distribution_group_delegation_fakes import (
    DL_ID,
    DEL_OID,
    DEL_UPN,
    dl_changes,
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
    delegate,
)


def _prepare(
    worker: FakeWorker,
    *,
    add_members: bool = True,
    changes=None,
    dir_synced: bool = False,
):
    seed_distribution_groups(worker)
    grp = group(dir_synced=dir_synced)
    if dir_synced:
        worker.groups[DL_ID.casefold()]["is_dir_synced"] = True
    changes = changes or dl_changes()
    return build_distribution_group_delegation_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(grp,),
        delegates=(delegate(),),
        requested_by_pair=dl_pair_map((grp,), (delegate(),), changes),
        add_delegates_as_members=add_members,
    )


def test_membership_added_and_verified_when_checkbox_on() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    prepared = _prepare(worker, add_members=True)
    assert prepared.scope is not None
    assert len(prepared.scope.membership_mutations) == 1
    clock = FakeClock()
    results = execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    membership = next(
        r
        for r in results
        if r.target.exchange_permission_kind
        == ExchangePermissionKind.GROUP_MEMBERSHIP.value
    )
    assert membership.outcome is TargetOutcome.SUCCEEDED
    assert membership.verification is VerificationState.VERIFIED_SUCCESS
    assert worker.group_members[DL_ID.casefold()]


def test_already_member_no_mutation() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    worker.group_members[DL_ID.casefold()] = [
        {
            "external_directory_object_id": DEL_OID,
            "primary_smtp_address": DEL_UPN,
            "display_name": "Alex",
        }
    ]
    prepared = _prepare(worker, add_members=True)
    assert prepared.scope is not None
    assert prepared.scope.membership_mutations == ()
    assert prepared.scope.targets[0].current_is_member is True
    clock = FakeClock()
    results = execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    member_ops = [
        c
        for c in worker.calls
        if c[0] == "add_distribution_group_member"
    ]
    assert member_ops == []
    assert not any(
        r.target.exchange_permission_kind
        == ExchangePermissionKind.GROUP_MEMBERSHIP.value
        for r in results
    )


def test_checkbox_off_skips_membership_io() -> None:
    worker = FakeWorker()
    prepared = _prepare(worker, add_members=False)
    assert prepared.scope is not None
    assert prepared.scope.membership_mutations == ()
    member_reads = [c for c in worker.calls if c[0] == "get_distribution_group_members"]
    assert member_reads == []


def test_membership_unverified_after_add() -> None:
    worker = FakeWorker()
    worker.auto_apply = False
    prepared = _prepare(worker, add_members=True)
    assert prepared.scope is not None
    clock = FakeClock()
    results = execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    membership = next(
        r
        for r in results
        if r.target.exchange_permission_kind
        == ExchangePermissionKind.GROUP_MEMBERSHIP.value
    )
    assert membership.outcome in {TargetOutcome.FAILED, TargetOutcome.UNCERTAIN}
    assert membership.verification in {
        VerificationState.VERIFICATION_FAILED,
        VerificationState.UNCERTAIN,
    }


def test_partial_when_membership_fails_permissions_succeed() -> None:
    worker = FakeWorker()
    worker.auto_apply = True

    prepared = _prepare(worker, add_members=True)
    assert prepared.scope is not None
    original = worker.request

    def request(operation, arguments=None, timeout_s=None):
        if operation == "add_distribution_group_member":
            from mono365.exchange.models import ExchangeWorkerResponse

            return ExchangeWorkerResponse(
                "r",
                False,
                error_code="access_denied",
                error_message="Denied.",
            )
        return original(operation, arguments, timeout_s)

    worker.request = request
    clock = FakeClock()
    results = execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    status = _aggregate_plan_status(results)
    assert status is ActionStatus.PARTIAL
    perms = [
        r
        for r in results
        if r.target.exchange_permission_kind
        in {
            ExchangePermissionKind.SEND_AS.value,
            ExchangePermissionKind.SEND_ON_BEHALF.value,
        }
    ]
    assert all(r.verification is VerificationState.VERIFIED_SUCCESS for r in perms)


def test_dir_synced_blocks_membership_not_delegation() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    prepared = _prepare(worker, add_members=True, dir_synced=True)
    assert prepared.scope is not None
    assert prepared.scope.membership_mutations == ()
    clock = FakeClock()
    results = execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert not any(
        r.target.exchange_permission_kind
        == ExchangePermissionKind.GROUP_MEMBERSHIP.value
        for r in results
    )
    perms = [
        r
        for r in results
        if r.target.exchange_permission_kind
        != ExchangePermissionKind.GROUP_MEMBERSHIP.value
    ]
    assert perms
    assert all(r.verification is VerificationState.VERIFIED_SUCCESS for r in perms)


def test_remove_send_as_leaves_membership() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    worker.group_members[DL_ID.casefold()] = [
        {
            "external_directory_object_id": DEL_OID,
            "primary_smtp_address": DEL_UPN,
            "display_name": "Alex",
        }
    ]
    worker.send_as[DL_ID.casefold()] = [delegate().exchange_identity]
    changes = dl_changes(
        send_as=ExchangePermissionOperation.REMOVE,
        behalf=ExchangePermissionOperation.NO_CHANGE,
    )
    prepared = _prepare(worker, add_members=False, changes=changes)
    assert prepared.scope is not None
    clock = FakeClock()
    execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert worker.group_members[DL_ID.casefold()]


def test_remove_send_on_behalf_leaves_membership() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    worker.group_members[DL_ID.casefold()] = [
        {
            "external_directory_object_id": DEL_OID,
            "primary_smtp_address": DEL_UPN,
            "display_name": "Alex",
        }
    ]
    worker.send_on_behalf[DL_ID.casefold()] = [delegate().exchange_identity]
    changes = dl_changes(
        send_as=ExchangePermissionOperation.NO_CHANGE,
        behalf=ExchangePermissionOperation.REMOVE,
    )
    prepared = _prepare(worker, add_members=False, changes=changes)
    assert prepared.scope is not None
    clock = FakeClock()
    execute_distribution_group_delegation_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert worker.group_members[DL_ID.casefold()]
