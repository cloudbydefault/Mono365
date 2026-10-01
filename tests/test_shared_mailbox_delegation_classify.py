"""Permission classification for shared mailbox delegation."""

from __future__ import annotations

from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegationMailbox,
    SharedMailboxDelegate,
    SharedMailboxDelegationTarget,
    SharedMailboxPermissionChange,
)
from mono365.actions.shared_mailbox_delegation_classify import (
    build_mutations_for_target,
    classify_permission_change,
    planned_change_label,
)


def _target(
    *,
    full: bool,
    send_as: bool,
    behalf: bool,
    changes: tuple[SharedMailboxPermissionChange, ...],
) -> SharedMailboxDelegationTarget:
    mailbox = SharedMailboxDelegationMailbox(
        exchange_identity="mb1",
        display_name="Support",
        primary_smtp_address="support@contoso.com",
        external_directory_object_id="mb-guid",
    )
    delegate = SharedMailboxDelegate(
        exchange_identity="delegate@contoso.com",
        object_id="user-guid",
        display_name="Alex",
        user_principal_name="alex@contoso.com",
        primary_smtp_address="alex@contoso.com",
    )
    return SharedMailboxDelegationTarget(
        mailbox=mailbox,
        delegate=delegate,
        current_full_access=full,
        current_send_as=send_as,
        current_send_on_behalf=behalf,
        requested_changes=changes,
    )


def test_grant_when_absent_becomes_mutation() -> None:
    effective, _ = classify_permission_change(
        ExchangePermissionKind.FULL_ACCESS,
        ExchangePermissionOperation.GRANT,
        currently_granted=False,
        auto_mapping=True,
    )
    assert effective is ExchangePermissionOperation.GRANT


def test_grant_when_present_is_no_change() -> None:
    effective, _ = classify_permission_change(
        ExchangePermissionKind.SEND_AS,
        ExchangePermissionOperation.GRANT,
        currently_granted=True,
        auto_mapping=False,
    )
    assert effective is ExchangePermissionOperation.NO_CHANGE


def test_remove_when_present_becomes_mutation() -> None:
    effective, _ = classify_permission_change(
        ExchangePermissionKind.SEND_ON_BEHALF,
        ExchangePermissionOperation.REMOVE,
        currently_granted=True,
        auto_mapping=False,
    )
    assert effective is ExchangePermissionOperation.REMOVE


def test_remove_when_absent_is_no_change() -> None:
    effective, _ = classify_permission_change(
        ExchangePermissionKind.FULL_ACCESS,
        ExchangePermissionOperation.REMOVE,
        currently_granted=False,
        auto_mapping=False,
    )
    assert effective is ExchangePermissionOperation.NO_CHANGE


def test_build_mutations_respects_auto_mapping_on_full_access_grant() -> None:
    target = _target(
        full=False,
        send_as=False,
        behalf=False,
        changes=(
            SharedMailboxPermissionChange(
                ExchangePermissionKind.FULL_ACCESS,
                ExchangePermissionOperation.GRANT,
                auto_mapping=False,
            ),
        ),
    )
    mutations = build_mutations_for_target(target)
    assert len(mutations) == 1
    assert mutations[0].auto_mapping is False


def test_planned_change_labels() -> None:
    assert (
        planned_change_label(
            ExchangePermissionKind.FULL_ACCESS,
            ExchangePermissionOperation.GRANT,
            currently_granted=True,
        )
        == "Already granted"
    )
    assert (
        planned_change_label(
            ExchangePermissionKind.SEND_AS,
            ExchangePermissionOperation.REMOVE,
            currently_granted=False,
        )
        == "Already absent"
    )
