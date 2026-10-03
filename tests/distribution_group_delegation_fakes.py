"""Fakes for distribution list delegation tests (no live Exchange)."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation import (
    DistributionGroupDelegationGroup,
    DistributionGroupDelegationMutation,
    DistributionGroupDelegationScope,
    DistributionGroupDelegationTarget,
    ExchangeDelegationResourceKind,
)
from mono365.actions.distribution_group_delegation_prepare import (
    build_dl_execution_steps,
    build_dl_membership_mutations,
    build_dl_scope_mutations,
)
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxPermissionChange,
)
from tests.shared_mailbox_delegation_fakes import (
    DEL_ID,
    DEL_OID,
    DEL_UPN,
    EPOCH,
    GENERATION,
    TENANT,
    FakeWorker,
    delegate,
    recipient_row,
    seed_standard,
)

DL_ID = "DL_TEST_MONO365"
DL_SMTP = "dl_test@contoso.com"
DL_OID = "dl-guid"
MESG_ID = "MESG_TEST_MONO365"
MESG_SMTP = "mesg_test@contoso.com"
MESG_OID = "mesg-guid"
DYN_ID = "DYN_TEST_MONO365"
DYN_SMTP = "dyn_test@contoso.com"


def group(
    *,
    identity: str = DL_ID,
    name: str = "DL_TEST_MONO365",
    smtp: str = DL_SMTP,
    object_id: str = DL_OID,
    recipient_type: str = "MailUniversalDistributionGroup",
    alias: str = "dl_test",
    dir_synced: bool = False,
) -> DistributionGroupDelegationGroup:
    return DistributionGroupDelegationGroup(
        exchange_identity=identity,
        display_name=name,
        alias=alias,
        primary_smtp_address=smtp,
        external_directory_object_id=object_id,
        recipient_type_details=recipient_type,
        is_dir_synced=dir_synced,
    )


def group_row(
    *,
    identity: str = DL_ID,
    display_name: str = "DL_TEST_MONO365",
    smtp: str = DL_SMTP,
    object_id: str = DL_OID,
    recipient_type: str = "MailUniversalDistributionGroup",
    alias: str = "dl_test",
    dir_synced: bool = False,
    is_dynamic: bool = False,
) -> dict:
    return {
        "identity": identity,
        "display_name": display_name,
        "primary_smtp_address": smtp,
        "external_directory_object_id": object_id,
        "recipient_type_details": recipient_type,
        "alias": alias,
        "is_dir_synced": dir_synced,
        "is_dynamic": is_dynamic,
    }


def seed_distribution_groups(worker: FakeWorker) -> None:
    seed_standard(worker)
    worker.groups[DL_ID.casefold()] = group_row()
    worker.groups[DL_SMTP.casefold()] = group_row()
    worker.groups[MESG_ID.casefold()] = group_row(
        identity=MESG_ID,
        display_name="MESG_TEST_MONO365",
        smtp=MESG_SMTP,
        object_id=MESG_OID,
        recipient_type="MailUniversalSecurityGroup",
        alias="mesg_test",
    )
    worker.groups[DYN_ID.casefold()] = group_row(
        identity=DYN_ID,
        display_name="DYN_TEST_MONO365",
        smtp=DYN_SMTP,
        object_id="dyn-guid",
        recipient_type="DynamicDistributionGroup",
        alias="dyn_test",
        is_dynamic=True,
    )
    worker.recipients[DL_ID.casefold()] = recipient_row(
        identity=DL_ID,
        display_name="DL_TEST_MONO365",
        smtp=DL_SMTP,
        object_id=DL_OID,
        recipient_type="MailUniversalDistributionGroup",
    )


def dl_changes(
    *,
    send_as=ExchangePermissionOperation.GRANT,
    behalf=ExchangePermissionOperation.GRANT,
) -> tuple[SharedMailboxPermissionChange, SharedMailboxPermissionChange]:
    return (
        SharedMailboxPermissionChange(ExchangePermissionKind.SEND_AS, send_as),
        SharedMailboxPermissionChange(ExchangePermissionKind.SEND_ON_BEHALF, behalf),
    )


def dl_pair_map(
    groups: tuple[DistributionGroupDelegationGroup, ...],
    delegates,
    changes,
) -> dict[tuple[str, str], tuple]:
    mapping: dict[tuple[str, str], tuple] = {}
    for item in groups:
        for person in delegates:
            mapping[
                (item.exchange_identity.casefold(), person.object_id.casefold())
            ] = changes
    return mapping


def dl_mutation(
    permission: ExchangePermissionKind,
    operation: ExchangePermissionOperation,
    *,
    resource: DistributionGroupDelegationGroup | None = None,
    person=None,
) -> DistributionGroupDelegationMutation:
    return DistributionGroupDelegationMutation(
        group=resource or group(),
        delegate=person or delegate(),
        permission=permission,
        operation=operation,
    )


def dl_scope_from_targets(
    targets: tuple[DistributionGroupDelegationTarget, ...],
    *,
    tenant: str = TENANT,
    generation: int = GENERATION,
    epoch: int = EPOCH,
    add_delegates_as_members: bool = False,
) -> DistributionGroupDelegationScope:
    mutations = build_dl_scope_mutations(targets)
    membership_mutations = build_dl_membership_mutations(
        targets,
        add_delegates_as_members=add_delegates_as_members,
    )
    return DistributionGroupDelegationScope(
        tenant_id=tenant,
        graph_generation=generation,
        exchange_epoch=epoch,
        resource_kind=ExchangeDelegationResourceKind.DISTRIBUTION_LIST,
        add_delegates_as_members=add_delegates_as_members,
        targets=targets,
        mutations=mutations,
        membership_mutations=membership_mutations,
        execution_steps=build_dl_execution_steps(
            targets,
            membership_mutations,
            mutations,
        ),
    )
