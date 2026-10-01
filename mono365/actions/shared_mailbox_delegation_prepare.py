"""Build frozen shared mailbox delegation scope from live Exchange reads."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.shared_mailbox_delegation import (
    ExchangeDelegationResourceKind,
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegationMailbox,
    SharedMailboxDelegationScope,
    SharedMailboxDelegationTarget,
    SharedMailboxDelegate,
    SharedMailboxPermissionChange,
)
from mono365.actions.shared_mailbox_delegation_classify import build_scope_mutations
from mono365.exchange.errors import ExchangeError
from mono365.exchange.shared_mailbox_permissions import (
    fetch_mailbox_full_access_delegates,
    fetch_mailbox_send_on_behalf_delegates,
    fetch_recipient,
    fetch_recipient_send_as_trustees,
    list_shared_mailboxes,
    permission_list_contains_delegate,
)
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.models import LiveUser
from mono365.graph.errors import GraphNotFoundError
from mono365.graph.users import GraphUsers
from mono365.targets.models import TargetIdentity


@dataclass(frozen=True, slots=True)
class SharedMailboxPrepareInput:
    mailboxes: tuple[SharedMailboxDelegationMailbox, ...]
    delegates: tuple[SharedMailboxDelegate, ...]
    permission_matrix: tuple[
        tuple[SharedMailboxPermissionChange, SharedMailboxPermissionChange, SharedMailboxPermissionChange],
        ...,
    ]


@dataclass(frozen=True, slots=True)
class SharedMailboxPrepareResult:
    scope: SharedMailboxDelegationScope | None
    block_message: str | None = None


def delegate_from_live_user(
    live: LiveUser,
    exchange_recipient_identity: str,
) -> SharedMailboxDelegate:
    return SharedMailboxDelegate(
        exchange_identity=exchange_recipient_identity,
        object_id=live.id,
        display_name=live.display_name or live.user_principal_name or live.id,
        user_principal_name=live.user_principal_name,
        primary_smtp_address=live.mail,
    )


def mailbox_from_snapshot(snapshot) -> SharedMailboxDelegationMailbox:
    return SharedMailboxDelegationMailbox(
        exchange_identity=snapshot.exchange_identity,
        display_name=snapshot.display_name,
        primary_smtp_address=snapshot.primary_smtp_address,
        external_directory_object_id=snapshot.external_directory_object_id,
    )


def validate_delegate_candidate(
    worker,
    live: LiveUser,
) -> SharedMailboxDelegate | str:
    candidate = (live.mail or live.user_principal_name or "").strip()
    if not candidate:
        return "Delegate must have a mail or UPN identity for Exchange validation."
    try:
        recipient = fetch_recipient(worker, candidate)
    except ExchangeError as error:
        return error.message
    object_id = live.id
    if recipient.external_directory_object_id and object_id:
        if (
            recipient.external_directory_object_id.casefold()
            != object_id.casefold()
        ):
            return "Exchange recipient does not match the selected Entra user."
    return delegate_from_live_user(live, recipient.identity)


def build_shared_mailbox_delegation_scope(
    exchange: ExchangeSessionService,
    *,
    tenant_id: str,
    graph_generation: int,
    mailboxes: tuple[SharedMailboxDelegationMailbox, ...],
    delegates: tuple[SharedMailboxDelegate, ...],
    requested_by_pair: dict[
        tuple[str, str],
        tuple[SharedMailboxPermissionChange, SharedMailboxPermissionChange, SharedMailboxPermissionChange],
    ],
) -> SharedMailboxPrepareResult:
    if not mailboxes:
        return SharedMailboxPrepareResult(None, "Select at least one shared mailbox.")
    if not delegates:
        return SharedMailboxPrepareResult(None, "Select at least one delegate.")
    if not exchange.verify_connection_active():
        return SharedMailboxPrepareResult(
            None,
            "Exchange Online is not connected.",
        )
    if not exchange.ensure_connected_for_tenant(tenant_id):
        return SharedMailboxPrepareResult(
            None,
            "Exchange Online tenant binding no longer matches this workflow.",
        )
    worker = exchange.worker_client()
    epoch = exchange.lifecycle_epoch
    unique_mailboxes = _dedupe_mailboxes(mailboxes)
    unique_delegates = _dedupe_delegates(delegates)
    targets: list[SharedMailboxDelegationTarget] = []
    for mailbox in unique_mailboxes:
        try:
            live_mailbox = fetch_recipient(worker, mailbox.exchange_identity)
        except ExchangeError as error:
            return SharedMailboxPrepareResult(None, error.message)
        if (
            live_mailbox.recipient_type_details or ""
        ).casefold() != "sharedmailbox":
            return SharedMailboxPrepareResult(
                None,
                f"“{mailbox.display_name}” is not a shared mailbox.",
            )
        identity_error = _mailbox_identity_drift(mailbox, live_mailbox)
        if identity_error:
            return SharedMailboxPrepareResult(None, identity_error)
        frozen_mailbox = SharedMailboxDelegationMailbox(
            exchange_identity=live_mailbox.identity,
            display_name=live_mailbox.display_name,
            primary_smtp_address=live_mailbox.primary_smtp_address,
            external_directory_object_id=live_mailbox.external_directory_object_id,
        )
        try:
            full_access = fetch_mailbox_full_access_delegates(
                worker, frozen_mailbox.exchange_identity
            )
            send_as = fetch_recipient_send_as_trustees(
                worker, frozen_mailbox.exchange_identity
            )
            send_on_behalf = fetch_mailbox_send_on_behalf_delegates(
                worker, frozen_mailbox.exchange_identity
            )
        except ExchangeError as error:
            return SharedMailboxPrepareResult(None, error.message)
        for delegate in unique_delegates:
            try:
                live_delegate = fetch_recipient(worker, delegate.exchange_identity)
            except ExchangeError as error:
                return SharedMailboxPrepareResult(None, error.message)
            delegate_error = _delegate_identity_drift(delegate, live_delegate)
            if delegate_error:
                return SharedMailboxPrepareResult(None, delegate_error)
            frozen_delegate = SharedMailboxDelegate(
                exchange_identity=live_delegate.identity,
                object_id=delegate.object_id,
                display_name=delegate.display_name,
                user_principal_name=delegate.user_principal_name,
                primary_smtp_address=live_delegate.primary_smtp_address
                or delegate.primary_smtp_address,
            )
            key = (
                mailbox.exchange_identity.casefold(),
                delegate.object_id.casefold(),
            )
            changes = requested_by_pair.get(key)
            if changes is None:
                continue
            has_full = permission_list_contains_delegate(
                full_access,
                delegate_exchange_identity=frozen_delegate.exchange_identity,
                delegate_object_id=frozen_delegate.object_id,
                delegate_primary_smtp=frozen_delegate.primary_smtp_address,
            )
            has_send_as = permission_list_contains_delegate(
                send_as,
                delegate_exchange_identity=frozen_delegate.exchange_identity,
                delegate_object_id=frozen_delegate.object_id,
                delegate_primary_smtp=frozen_delegate.primary_smtp_address,
            )
            has_behalf = permission_list_contains_delegate(
                send_on_behalf,
                delegate_exchange_identity=frozen_delegate.exchange_identity,
                delegate_object_id=frozen_delegate.object_id,
                delegate_primary_smtp=frozen_delegate.primary_smtp_address,
            )
            targets.append(
                SharedMailboxDelegationTarget(
                    mailbox=frozen_mailbox,
                    delegate=frozen_delegate,
                    current_full_access=has_full,
                    current_send_as=has_send_as,
                    current_send_on_behalf=has_behalf,
                    requested_changes=changes,
                )
            )
    if not targets:
        return SharedMailboxPrepareResult(
            None,
            "No mailbox/delegate pairs to review.",
        )
    if not any(
        change.operation is not ExchangePermissionOperation.NO_CHANGE
        for target in targets
        for change in target.requested_changes
    ):
        return SharedMailboxPrepareResult(
            None,
            "Select at least one permission change other than No change.",
        )
    mutations = build_scope_mutations(tuple(targets))
    if not mutations:
        return SharedMailboxPrepareResult(
            None,
            "All selected changes are already satisfied in Exchange.",
        )
    scope = SharedMailboxDelegationScope(
        tenant_id=tenant_id,
        graph_generation=graph_generation,
        exchange_epoch=epoch,
        resource_kind=ExchangeDelegationResourceKind.SHARED_MAILBOX,
        targets=tuple(targets),
        mutations=mutations,
    )
    return SharedMailboxPrepareResult(scope)


def resolve_delegates_from_identities(
    worker,
    users: GraphUsers,
    identities: tuple[TargetIdentity, ...],
) -> tuple[SharedMailboxDelegate, ...] | str:
    resolved: list[SharedMailboxDelegate] = []
    seen: set[str] = set()
    for identity in identities:
        object_id = identity.stable_identifier
        key = object_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        try:
            live = users.get(object_id)
        except GraphNotFoundError:
            return "A selected delegate is no longer available in the tenant."
        outcome = validate_delegate_candidate(worker, live)
        if isinstance(outcome, str):
            return outcome
        resolved.append(outcome)
    if not resolved:
        return "Select at least one valid delegate."
    return tuple(resolved)


def _dedupe_mailboxes(
    mailboxes: tuple[SharedMailboxDelegationMailbox, ...],
) -> tuple[SharedMailboxDelegationMailbox, ...]:
    seen: set[str] = set()
    unique: list[SharedMailboxDelegationMailbox] = []
    for mailbox in mailboxes:
        key = mailbox.exchange_identity.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(mailbox)
    return tuple(unique)


def _dedupe_delegates(
    delegates: tuple[SharedMailboxDelegate, ...],
) -> tuple[SharedMailboxDelegate, ...]:
    seen: set[str] = set()
    unique: list[SharedMailboxDelegate] = []
    for delegate in delegates:
        key = delegate.object_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(delegate)
    return tuple(unique)


def _optional_text_match(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return True
    return left.casefold() == right.casefold()


def _mailbox_identity_drift(frozen: SharedMailboxDelegationMailbox, live) -> str | None:
    live_object_id = live.external_directory_object_id
    if frozen.external_directory_object_id and live_object_id:
        if frozen.external_directory_object_id.casefold() != live_object_id.casefold():
            return "Shared mailbox identity changed after selection."
    elif frozen.exchange_identity.casefold() != live.identity.casefold():
        return "Shared mailbox identity changed after selection."
    if not _optional_text_match(
        frozen.primary_smtp_address, live.primary_smtp_address
    ):
        return "Shared mailbox identity evidence changed after selection."
    return None


def _delegate_identity_drift(frozen: SharedMailboxDelegate, live) -> str | None:
    live_object_id = live.external_directory_object_id
    if not live_object_id:
        return "Exchange recipient does not include a directory object ID."
    if live_object_id.casefold() != frozen.object_id.casefold():
        return "Exchange recipient does not match the selected Entra user."
    if (
        frozen.exchange_identity
        and live.identity.casefold() != frozen.exchange_identity.casefold()
        and live_object_id.casefold() != frozen.object_id.casefold()
    ):
        return "Delegate resolved to a different Exchange recipient."
    return None


def load_shared_mailbox_inventory(
    exchange: ExchangeSessionService,
    tenant_id: str,
) -> tuple[SharedMailboxDelegationMailbox, ...] | str:
    if not exchange.verify_connection_active():
        return "Exchange Online is not connected."
    if not exchange.ensure_connected_for_tenant(tenant_id):
        return "Exchange Online tenant binding no longer matches this workflow."
    worker = exchange.worker_client()
    try:
        rows = list_shared_mailboxes(worker)
    except ExchangeError as error:
        return error.message
    return tuple(
        SharedMailboxDelegationMailbox(
            exchange_identity=row.exchange_identity,
            display_name=row.display_name,
            primary_smtp_address=row.primary_smtp_address,
            external_directory_object_id=row.external_directory_object_id,
        )
        for row in rows
    )
