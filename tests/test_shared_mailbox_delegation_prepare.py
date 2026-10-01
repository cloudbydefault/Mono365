"""Shared mailbox delegation preview preparation."""

from __future__ import annotations

from mono365.actions.shared_mailbox_delegation import ExchangePermissionOperation
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
    resolve_delegates_from_identities,
)
from mono365.exchange.models import ExchangeWorkerResponse
from tests.shared_mailbox_delegation_fakes import (
    DEL_ID,
    DEL_OID,
    DEL_UPN,
    GENERATION,
    MB_ID,
    TENANT,
    FakeExchange,
    FakeUsers,
    FakeWorker,
    delegate,
    grant_changes,
    identity_for,
    live_user,
    mailbox,
    pair_map,
    recipient_row,
    seed_standard,
)


def _prepare(worker: FakeWorker, mailboxes=None, delegates=None, changes=None):
    mailboxes = mailboxes or (mailbox(),)
    delegates = delegates or (delegate(),)
    changes = changes or grant_changes(send_as=ExchangePermissionOperation.NO_CHANGE, behalf=ExchangePermissionOperation.NO_CHANGE)
    exchange = FakeExchange(worker)
    return build_shared_mailbox_delegation_scope(
        exchange,
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=mailboxes,
        delegates=delegates,
        requested_by_pair=pair_map(mailboxes, delegates, changes),
    )


def test_shared_mailbox_reread_remains_shared() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    result = _prepare(worker)
    assert result.block_message is None
    assert result.scope is not None
    assert result.scope.targets[0].mailbox.exchange_identity == MB_ID


def test_mailbox_becomes_user_mailbox_blocked() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.recipients[MB_ID.casefold()]["recipient_type_details"] = "UserMailbox"
    result = _prepare(worker)
    assert result.scope is None
    assert result.block_message is not None
    assert "not a shared mailbox" in result.block_message


def test_delegate_graph_object_reread() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    users = FakeUsers({DEL_OID: live_user()})
    resolved = resolve_delegates_from_identities(
        worker, users, (identity_for(),)
    )
    assert not isinstance(resolved, str)
    assert resolved[0].object_id == DEL_OID
    assert resolved[0].exchange_identity == DEL_ID


def test_exchange_recipient_matches_entra_object_id() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    result = _prepare(worker)
    assert result.scope is not None
    assert result.scope.targets[0].delegate.object_id == DEL_OID


def test_exchange_recipient_object_id_mismatch_blocked() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.recipients[DEL_ID.casefold()]["external_directory_object_id"] = "other-guid"
    result = _prepare(worker)
    assert result.scope is None
    assert result.block_message is not None
    assert "does not match" in result.block_message


def test_delegate_no_longer_exchange_recipient_blocked() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    del worker.recipients[DEL_ID.casefold()]
    result = _prepare(worker)
    assert result.scope is None
    assert result.block_message is not None


def test_full_access_read_failure_blocks_preview() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.failures["get_mailbox_full_access_permissions"] = ExchangeWorkerResponse(
        "r", False, error_message="Full Access read failed."
    )
    result = _prepare(worker)
    assert result.scope is None
    assert "Full Access" in (result.block_message or "")


def test_send_as_read_failure_blocks_preview() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.failures["get_recipient_send_as_permissions"] = ExchangeWorkerResponse(
        "r", False, error_message="Send As read failed."
    )
    result = _prepare(worker)
    assert result.scope is None
    assert "Send As" in (result.block_message or "")


def test_send_on_behalf_read_failure_blocks_preview() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.failures["get_mailbox_send_on_behalf_permissions"] = ExchangeWorkerResponse(
        "r", False, error_message="Send on Behalf read failed."
    )
    result = _prepare(worker)
    assert result.scope is None
    assert "Send on Behalf" in (result.block_message or "")


def test_duplicate_mailbox_selection_deduped() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    result = _prepare(worker, mailboxes=(mailbox(), mailbox()))
    assert result.scope is not None
    assert len(result.scope.targets) == 1


def test_duplicate_delegate_selection_deduped() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    result = _prepare(worker, delegates=(delegate(), delegate()))
    assert result.scope is not None
    assert len(result.scope.targets) == 1


def test_mailbox_then_delegate_order_preserved() -> None:
    worker = FakeWorker()
    second = mailbox(identity="finance", name="Finance", smtp="finance@contoso.com", object_id="mb-2")
    other = delegate(identity="bob@contoso.com", object_id="bob-guid", name="Bob", upn="bob@contoso.com", smtp="bob@contoso.com")
    seed_standard(worker)
    worker.recipients["finance"] = recipient_row(
        identity="finance", display_name="Finance", smtp="finance@contoso.com", object_id="mb-2"
    )
    worker.recipients["bob@contoso.com"] = recipient_row(
        identity="bob@contoso.com",
        display_name="Bob",
        smtp="bob@contoso.com",
        object_id="bob-guid",
        recipient_type="UserMailbox",
    )
    mailboxes = (mailbox(), second)
    delegates = (delegate(), other)
    result = _prepare(worker, mailboxes=mailboxes, delegates=delegates)
    assert result.scope is not None
    pairs = [
        (row.mailbox.exchange_identity, row.delegate.object_id)
        for row in result.scope.targets
    ]
    assert pairs == [
        (MB_ID, DEL_OID),
        (MB_ID, "bob-guid"),
        ("finance", DEL_OID),
        ("finance", "bob-guid"),
    ]


def test_no_real_permission_differences_blocked_as_noop() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    worker.full_access[MB_ID] = [DEL_ID]
    result = _prepare(
        worker,
        changes=grant_changes(
            full=ExchangePermissionOperation.GRANT,
            send_as=ExchangePermissionOperation.NO_CHANGE,
            behalf=ExchangePermissionOperation.NO_CHANGE,
        ),
    )
    assert result.scope is None
    assert result.block_message is not None
    assert "already satisfied" in result.block_message
