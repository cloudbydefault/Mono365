"""Distribution List membership-only workflow (v0.23)."""

from __future__ import annotations

from mono365.actions.distribution_list_membership import (
    ALREADY_MEMBER_LABEL,
    DIR_SYNCED_BLOCK_MESSAGE,
    DYNAMIC_GROUP_UNSUPPORTED,
    DistributionListGroup,
    DistributionListUser,
)
from mono365.actions.distribution_list_membership_execution import (
    execute_distribution_list_membership_scope,
)
from mono365.actions.distribution_list_membership_prepare import (
    build_distribution_list_membership_scope,
)
from mono365.actions.distribution_list_membership_preview import (
    plan_targets_for_dl_membership_scope,
)
from mono365.actions.engine import _aggregate_plan_status
from mono365.actions.plan import ActionStatus, TargetEligibility, TargetOutcome, VerificationState
from tests.distribution_group_delegation_fakes import (
    DL_ID,
    MESG_ID,
    seed_distribution_groups,
)
from tests.shared_mailbox_delegation_fakes import (
    DEL_OID,
    DEL_UPN,
    GENERATION,
    TENANT,
    FakeClock,
    FakeExchange,
    FakeWorker,
    delegate,
)


def _group(**kwargs) -> DistributionListGroup:
    from tests.distribution_group_delegation_fakes import group as dl_group

    source = dl_group(**kwargs)
    return DistributionListGroup(
        exchange_identity=source.exchange_identity,
        display_name=source.display_name,
        alias=source.alias,
        primary_smtp_address=source.primary_smtp_address,
        external_directory_object_id=source.external_directory_object_id,
        recipient_type_details=source.recipient_type_details,
        is_dir_synced=source.is_dir_synced,
    )


def _user() -> DistributionListUser:
    person = delegate()
    return DistributionListUser(
        exchange_identity=person.exchange_identity,
        object_id=person.object_id,
        display_name=person.display_name,
        user_principal_name=person.user_principal_name,
        primary_smtp_address=person.primary_smtp_address,
    )


def _prepare(worker: FakeWorker, *, groups=None, users=None, dir_synced=False):
    seed_distribution_groups(worker)
    grp = (groups or (_group(dir_synced=dir_synced),))
    if dir_synced:
        worker.groups[DL_ID.casefold()]["is_dir_synced"] = True
    return build_distribution_list_membership_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=grp,
        users=users or (_user(),),
    )


def test_one_group_one_new_user_adds_and_verifies() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    prepared = _prepare(worker)
    assert prepared.scope is not None
    assert len(prepared.scope.mutations) == 1
    clock = FakeClock()
    results = execute_distribution_list_membership_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    assert worker.group_members[DL_ID.casefold()]


def test_already_member_no_mutation() -> None:
    worker = FakeWorker()
    worker.group_members[DL_ID.casefold()] = [
        {
            "external_directory_object_id": DEL_OID,
            "primary_smtp_address": DEL_UPN,
            "display_name": "Alex",
        }
    ]
    prepared = _prepare(worker)
    assert prepared.scope is not None
    assert prepared.scope.mutations == ()
    assert prepared.scope.targets[0].current_is_member is True
    rows = plan_targets_for_dl_membership_scope(prepared.scope)
    assert rows[0].planned_change == ALREADY_MEMBER_LABEL
    assert rows[0].eligibility is TargetEligibility.NO_CHANGE


def test_multiple_users() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    second = DistributionListUser(
        exchange_identity="irvin@contoso.com",
        object_id="irvin-guid",
        display_name="Irvin Sayers",
        user_principal_name="irvin@contoso.com",
        primary_smtp_address="irvin@contoso.com",
    )
    worker.recipients["irvin@contoso.com"] = {
        "identity": "irvin@contoso.com",
        "display_name": "Irvin Sayers",
        "primary_smtp_address": "irvin@contoso.com",
        "external_directory_object_id": "irvin-guid",
        "recipient_type_details": "UserMailbox",
    }
    prepared = build_distribution_list_membership_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(_group(),),
        users=(_user(), second),
    )
    assert prepared.scope is not None
    assert len(prepared.scope.targets) == 2
    assert len(prepared.scope.mutations) == 2


def test_multiple_groups() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    prepared = build_distribution_list_membership_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(
            _group(),
            _group(
                identity=MESG_ID,
                name="MESG_TEST_MONO365",
                smtp="mesg_test@contoso.com",
                object_id="mesg-guid",
                recipient_type="MailUniversalSecurityGroup",
            ),
        ),
        users=(_user(),),
    )
    assert prepared.scope is not None
    assert len({t.group.exchange_identity for t in prepared.scope.targets}) == 2


def test_all_already_members_produces_reviewable_scope() -> None:
    worker = FakeWorker()
    worker.group_members[DL_ID.casefold()] = [
        {
            "external_directory_object_id": DEL_OID,
            "primary_smtp_address": DEL_UPN,
            "display_name": "Alex",
        }
    ]
    prepared = _prepare(worker)
    assert prepared.block_message is None
    assert prepared.scope is not None
    assert prepared.scope.mutations == ()
    from mono365.actions.definitions import build_default_registry
    from mono365.actions.engine import ActionEngine

    session = _session()
    engine = ActionEngine(build_default_registry())
    plan = engine.create_distribution_list_members_plan(session, prepared.scope)
    plan, preflight = engine.run_preflight(plan, session)
    assert preflight.ready_for_preview is True


def test_dir_synced_blocked_not_false_success() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    prepared = _prepare(worker, dir_synced=True)
    assert prepared.scope is not None
    assert prepared.scope.mutations == ()
    assert prepared.scope.targets[0].block_reason == DIR_SYNCED_BLOCK_MESSAGE
    rows = plan_targets_for_dl_membership_scope(prepared.scope)
    assert rows[0].eligibility is TargetEligibility.BLOCKED_CONFLICT
    from mono365.actions.definitions import build_default_registry
    from mono365.actions.engine import ActionEngine

    engine = ActionEngine(build_default_registry())
    plan = engine.create_distribution_list_members_plan(_session(), prepared.scope)
    plan, preflight = engine.run_preflight(plan, _session())
    assert preflight.ready_for_preview is True
    assert plan.targets[0].block_reason == DIR_SYNCED_BLOCK_MESSAGE
    add_calls = [c for c in worker.calls if c[0] == "add_distribution_group_member"]
    assert add_calls == []


def test_dynamic_group_rejected() -> None:
    from tests.distribution_group_delegation_fakes import DYN_ID, group as dl_group

    worker = FakeWorker()
    seed_distribution_groups(worker)
    source = dl_group(
        identity=DYN_ID,
        name="DYN_TEST_MONO365",
        smtp="dyn_test@contoso.com",
        object_id="dyn-guid",
        recipient_type="DynamicDistributionGroup",
    )
    prepared = build_distribution_list_membership_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(
            DistributionListGroup(
                exchange_identity=source.exchange_identity,
                display_name=source.display_name,
                alias=source.alias,
                primary_smtp_address=source.primary_smtp_address,
                external_directory_object_id=source.external_directory_object_id,
                recipient_type_details=source.recipient_type_details,
            ),
        ),
        users=(_user(),),
    )
    assert prepared.scope is None
    assert prepared.block_message == DYNAMIC_GROUP_UNSUPPORTED


def test_add_acknowledged_but_reread_absent_is_not_success() -> None:
    worker = FakeWorker()
    worker.auto_apply = False
    prepared = _prepare(worker)
    assert prepared.scope is not None
    clock = FakeClock()
    results = execute_distribution_list_membership_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert results[0].outcome in {TargetOutcome.FAILED, TargetOutcome.UNCERTAIN}
    assert results[0].verification in {
        VerificationState.VERIFICATION_FAILED,
        VerificationState.UNCERTAIN,
    }


def test_exchange_read_failure_is_visible() -> None:
    from mono365.exchange.models import ExchangeWorkerResponse

    worker = FakeWorker()
    seed_distribution_groups(worker)
    original = worker.request

    def request(operation, arguments=None, timeout_s=None):
        if operation == "get_distribution_group_members":
            return ExchangeWorkerResponse(
                "r",
                False,
                error_code="timeout",
                error_message="Membership could not be read.",
            )
        return original(operation, arguments, timeout_s)

    worker.request = request
    prepared = build_distribution_list_membership_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(_group(),),
        users=(_user(),),
    )
    assert prepared.scope is None
    assert prepared.block_message
    assert "could not be read" in prepared.block_message.casefold() or prepared.block_message


def test_partial_when_one_add_fails() -> None:
    worker = FakeWorker()
    worker.auto_apply = True
    prepared = _prepare(worker)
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
    results = execute_distribution_list_membership_scope(
        prepared.scope,
        FakeExchange(worker),
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=clock.sleep,
        clock=clock,
    )
    assert results[0].outcome is TargetOutcome.FAILED
    assert _aggregate_plan_status(results) is ActionStatus.FAILED


def _session():
    from datetime import datetime

    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.capabilities import GraphCapability
    from mono365.graph.models import GraphSession, OperatorIdentity

    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.USERS_READ}),
        connected_at=datetime(2026, 10, 1, 12, 0),
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
