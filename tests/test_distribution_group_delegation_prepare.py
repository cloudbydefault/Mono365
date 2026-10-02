"""Distribution list delegation preview preparation."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation import ExchangePermissionKind
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.actions.shared_mailbox_delegation import ExchangePermissionOperation
from tests.distribution_group_delegation_fakes import (
    DL_ID,
    DYN_ID,
    DYN_SMTP,
    MESG_ID,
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


def _prepare(worker: FakeWorker, groups=None, delegates=None, changes=None):
    groups = groups or (group(),)
    delegates = delegates or (delegate(),)
    changes = changes or dl_changes()
    exchange = FakeExchange(worker)
    return build_distribution_group_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=groups,
        delegates=delegates,
        requested_by_pair=dl_pair_map(groups, delegates, changes),
    )


def test_one_group_one_delegate() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    result = _prepare(worker)
    assert result.block_message is None
    assert result.scope is not None
    assert result.scope.targets[0].group.exchange_identity == DL_ID
    assert all(
        mutation.permission is not ExchangePermissionKind.FULL_ACCESS
        for mutation in result.scope.mutations
    )


def test_multiple_groups_one_delegate() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    result = _prepare(
        worker,
        groups=(
            group(),
            group(
                identity=MESG_ID,
                name="MESG_TEST_MONO365",
                smtp="mesg_test@contoso.com",
                object_id="mesg-guid",
                recipient_type="MailUniversalSecurityGroup",
            ),
        ),
    )
    assert result.scope is not None
    assert len({target.group.exchange_identity for target in result.scope.targets}) == 2


def test_multiple_groups_multiple_delegates() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    second = delegate(
        identity="jamie@contoso.com",
        object_id="jamie-guid",
        upn="jamie@contoso.com",
    )
    worker.recipients["jamie@contoso.com"] = {
        "identity": "jamie@contoso.com",
        "display_name": "Jamie",
        "primary_smtp_address": "jamie@contoso.com",
        "external_directory_object_id": "jamie-guid",
        "recipient_type_details": "UserMailbox",
    }
    mesg = group(
        identity=MESG_ID,
        name="MESG_TEST_MONO365",
        smtp="mesg_test@contoso.com",
        object_id="mesg-guid",
        recipient_type="MailUniversalSecurityGroup",
    )
    result = _prepare(
        worker,
        groups=(group(), mesg),
        delegates=(delegate(), second),
    )
    assert result.scope is not None
    assert len(result.scope.targets) == 4
    assert all(
        mutation.permission is not ExchangePermissionKind.FULL_ACCESS
        for mutation in result.scope.mutations
    )


def test_one_group_multiple_delegates() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    second = delegate(identity="jamie@contoso.com", object_id="jamie-guid", upn="jamie@contoso.com")
    worker.recipients["jamie@contoso.com"] = {
        "identity": "jamie@contoso.com",
        "display_name": "Jamie",
        "primary_smtp_address": "jamie@contoso.com",
        "external_directory_object_id": "jamie-guid",
        "recipient_type_details": "UserMailbox",
    }
    result = _prepare(worker, delegates=(delegate(), second))
    assert result.scope is not None
    assert len({target.delegate.object_id for target in result.scope.targets}) == 2


def test_send_as_and_behalf_operations() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    for send_as, behalf in (
        (ExchangePermissionOperation.GRANT, ExchangePermissionOperation.NO_CHANGE),
        (ExchangePermissionOperation.REMOVE, ExchangePermissionOperation.NO_CHANGE),
        (ExchangePermissionOperation.NO_CHANGE, ExchangePermissionOperation.GRANT),
        (ExchangePermissionOperation.NO_CHANGE, ExchangePermissionOperation.REMOVE),
    ):
        if send_as is ExchangePermissionOperation.REMOVE:
            worker.send_as[DL_ID.casefold()] = [delegate().exchange_identity]
        if behalf is ExchangePermissionOperation.REMOVE:
            worker.send_on_behalf[DL_ID.casefold()] = [delegate().exchange_identity]
        result = _prepare(worker, changes=dl_changes(send_as=send_as, behalf=behalf))
        assert result.scope is not None or send_as is ExchangePermissionOperation.NO_CHANGE


def test_dynamic_group_prepare_blocks() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    result = _prepare(
        worker,
        groups=(
            group(
                identity=DYN_ID,
                name="DYN_TEST_MONO365",
                smtp=DYN_SMTP,
                object_id="dyn-guid",
                recipient_type="DynamicDistributionGroup",
            ),
        ),
    )
    assert result.scope is None
    assert "Dynamic" in (result.block_message or "")


def test_dir_synced_group_is_allowed() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.groups[DL_ID.casefold()]["is_dir_synced"] = True
    result = _prepare(worker, groups=(group(dir_synced=True),))
    assert result.scope is not None
    assert result.scope.targets[0].group.is_dir_synced is True


def test_resource_identity_mismatch_blocks() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.groups[DL_ID.casefold()]["external_directory_object_id"] = "other-guid"
    result = _prepare(worker)
    assert result.scope is None
    assert "identity" in (result.block_message or "").casefold()


def test_recipient_type_change_blocks() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.groups[DL_ID.casefold()]["recipient_type_details"] = "UserMailbox"
    result = _prepare(worker)
    assert result.scope is None
    assert result.block_message is not None


def test_delegate_mismatch_blocks() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.recipients["alex@contoso.com"]["external_directory_object_id"] = "other"
    result = _prepare(worker)
    assert result.scope is None


def test_tenant_mismatch_blocks() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    exchange = FakeExchange(worker, tenant="other-tenant")
    result = build_distribution_group_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(group(),),
        delegates=(delegate(),),
        requested_by_pair=dl_pair_map((group(),), (delegate(),), dl_changes()),
    )
    assert result.scope is None


def test_exchange_epoch_is_frozen() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    result = _prepare(worker)
    assert result.scope is not None
    assert result.scope.exchange_epoch == 7
