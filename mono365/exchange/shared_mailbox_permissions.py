"""Exchange Online read helpers for shared mailbox delegation."""

from __future__ import annotations

import re

from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import (
    ExchangeDelegatePermissionIdentity,
    ExchangeDelegateSearchResult,
    ExchangeRecipientSnapshot,
    ExchangeSharedMailboxSnapshot,
)
from mono365.exchange.worker import ExchangeWorkerClient

_SHARED_MAILBOX = "sharedmailbox"
_USER_MAILBOX = "usermailbox"
_DELEGATE_SEARCH_MAX = 25


def _parse_delegate_rows(rows: object) -> tuple[ExchangeDelegatePermissionIdentity, ...]:
    if not isinstance(rows, list):
        return ()
    snapshots: list[ExchangeDelegatePermissionIdentity] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        identity = str(row.get("identity") or "").strip()
        if not identity:
            continue
        snapshots.append(
            ExchangeDelegatePermissionIdentity(
                identity=identity,
                display_name=(
                    str(row.get("display_name"))
                    if row.get("display_name")
                    else None
                ),
                primary_smtp_address=(
                    str(row.get("primary_smtp_address"))
                    if row.get("primary_smtp_address")
                    else None
                ),
                external_directory_object_id=(
                    str(row.get("external_directory_object_id"))
                    if row.get("external_directory_object_id")
                    else None
                ),
            )
        )
    return tuple(snapshots)


def list_shared_mailboxes(
    worker: ExchangeWorkerClient,
) -> tuple[ExchangeSharedMailboxSnapshot, ...]:
    response = worker.request("list_shared_mailboxes", timeout_s=120.0)
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Shared mailboxes could not be listed.",
            code=response.error_code or "mailbox_list_failed",
            ambiguity=response.ambiguity,
        )
    mailboxes = response.result.get("mailboxes")
    if not isinstance(mailboxes, list):
        return ()
    snapshots: list[ExchangeSharedMailboxSnapshot] = []
    seen: set[str] = set()
    for row in mailboxes:
        if not isinstance(row, dict):
            continue
        recipient_type = str(row.get("recipient_type_details") or "")
        if recipient_type.casefold() != _SHARED_MAILBOX:
            continue
        exchange_identity = str(row.get("exchange_identity") or "").strip()
        if not exchange_identity:
            continue
        key = exchange_identity.casefold()
        if key in seen:
            continue
        seen.add(key)
        snapshots.append(
            ExchangeSharedMailboxSnapshot(
                exchange_identity=exchange_identity,
                display_name=str(row.get("display_name") or exchange_identity),
                primary_smtp_address=(
                    str(row.get("primary_smtp_address"))
                    if row.get("primary_smtp_address")
                    else None
                ),
                external_directory_object_id=(
                    str(row.get("external_directory_object_id"))
                    if row.get("external_directory_object_id")
                    else None
                ),
                recipient_type_details=recipient_type or None,
            )
        )
    return tuple(snapshots)


def search_delegate_recipients(
    worker: ExchangeWorkerClient,
    query: str,
    *,
    limit: int = _DELEGATE_SEARCH_MAX,
) -> tuple[ExchangeDelegateSearchResult, ...]:
    needle = query.strip()
    if not needle:
        raise ValueError("Enter at least 2 characters.")
    if len(needle) < 2:
        raise ValueError("Enter at least 2 characters.")
    cap = max(1, min(int(limit), _DELEGATE_SEARCH_MAX))
    response = worker.request(
        "search_delegate_recipients",
        {"query": needle, "limit": cap},
        timeout_s=60.0,
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Delegate recipients could not be searched.",
            code=response.error_code or "delegate_search_failed",
            ambiguity=response.ambiguity,
        )
    rows = response.result.get("recipients")
    if not isinstance(rows, list):
        return ()
    results: list[ExchangeDelegateSearchResult] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        recipient_type = str(row.get("recipient_type_details") or "")
        if recipient_type.casefold() != _USER_MAILBOX:
            continue
        exchange_identity = str(
            row.get("exchange_identity") or row.get("identity") or ""
        ).strip()
        if not exchange_identity:
            continue
        object_id = (
            str(row.get("external_directory_object_id")).strip()
            if row.get("external_directory_object_id")
            else ""
        )
        key = object_id.casefold() if object_id else exchange_identity.casefold()
        if key in seen:
            continue
        seen.add(key)
        results.append(
            ExchangeDelegateSearchResult(
                exchange_identity=exchange_identity,
                display_name=str(row.get("display_name") or exchange_identity),
                primary_smtp_address=(
                    str(row.get("primary_smtp_address"))
                    if row.get("primary_smtp_address")
                    else None
                ),
                user_principal_name=(
                    str(row.get("user_principal_name"))
                    if row.get("user_principal_name")
                    else None
                ),
                external_directory_object_id=object_id or None,
                recipient_type_details=recipient_type,
            )
        )
        if len(results) >= cap:
            break
    return tuple(results)


def fetch_recipient(
    worker: ExchangeWorkerClient,
    identity: str,
) -> ExchangeRecipientSnapshot:
    response = worker.request("get_recipient", {"identity": identity})
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Recipient could not be resolved.",
            code=response.error_code or "recipient_lookup_failed",
            ambiguity=response.ambiguity,
        )
    result = response.result
    resolved = str(result.get("identity") or identity)
    return ExchangeRecipientSnapshot(
        identity=resolved,
        display_name=str(result.get("display_name") or resolved),
        primary_smtp_address=(
            str(result.get("primary_smtp_address"))
            if result.get("primary_smtp_address")
            else None
        ),
        external_directory_object_id=(
            str(result.get("external_directory_object_id"))
            if result.get("external_directory_object_id")
            else None
        ),
        recipient_type_details=(
            str(result.get("recipient_type_details"))
            if result.get("recipient_type_details")
            else None
        ),
    )


def fetch_mailbox_full_access_delegates(
    worker: ExchangeWorkerClient,
    mailbox_identity: str,
) -> tuple[ExchangeDelegatePermissionIdentity, ...]:
    response = worker.request(
        "get_mailbox_full_access_permissions",
        {"identity": mailbox_identity},
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Full Access permissions could not be read.",
            code=response.error_code or "full_access_read_failed",
            ambiguity=response.ambiguity,
        )
    return _parse_delegate_rows(response.result.get("delegates"))


def fetch_recipient_send_as_trustees(
    worker: ExchangeWorkerClient,
    mailbox_identity: str,
) -> tuple[ExchangeDelegatePermissionIdentity, ...]:
    response = worker.request(
        "get_recipient_send_as_permissions",
        {"identity": mailbox_identity},
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Send As permissions could not be read.",
            code=response.error_code or "send_as_read_failed",
            ambiguity=response.ambiguity,
        )
    return _parse_delegate_rows(response.result.get("trustees"))


def fetch_mailbox_send_on_behalf_delegates(
    worker: ExchangeWorkerClient,
    mailbox_identity: str,
) -> tuple[ExchangeDelegatePermissionIdentity, ...]:
    response = worker.request(
        "get_mailbox_send_on_behalf_permissions",
        {"identity": mailbox_identity},
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Send on Behalf permissions could not be read.",
            code=response.error_code or "send_on_behalf_read_failed",
            ambiguity=response.ambiguity,
        )
    return _parse_delegate_rows(response.result.get("delegates"))


_GUID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)


def _delegate_identity_tokens(*values: str | None) -> set[str]:
    tokens: set[str] = set()
    for value in values:
        if not value:
            continue
        folded = value.strip().casefold()
        if not folded:
            continue
        tokens.add(folded)
        for match in _GUID_PATTERN.findall(value):
            tokens.add(match.casefold())
    return tokens


def delegate_identity_matches(
    permission_row: ExchangeDelegatePermissionIdentity,
    *,
    delegate_exchange_identity: str,
    delegate_object_id: str | None,
    delegate_primary_smtp: str | None,
    delegate_user_principal_name: str | None = None,
) -> bool:
    row_tokens = _delegate_identity_tokens(
        permission_row.identity,
        permission_row.primary_smtp_address,
        permission_row.external_directory_object_id,
        permission_row.display_name,
    )
    delegate_tokens = _delegate_identity_tokens(
        delegate_exchange_identity,
        delegate_object_id,
        delegate_primary_smtp,
        delegate_user_principal_name,
    )
    if row_tokens & delegate_tokens:
        return True
    row_id = permission_row.identity.casefold()
    for token in delegate_tokens:
        if token and token in row_id:
            return True
    return False


def permission_list_contains_delegate(
    rows: tuple[ExchangeDelegatePermissionIdentity, ...],
    *,
    delegate_exchange_identity: str,
    delegate_object_id: str | None,
    delegate_primary_smtp: str | None,
    delegate_user_principal_name: str | None = None,
) -> bool:
    for row in rows:
        if delegate_identity_matches(
            row,
            delegate_exchange_identity=delegate_exchange_identity,
            delegate_object_id=delegate_object_id,
            delegate_primary_smtp=delegate_primary_smtp,
            delegate_user_principal_name=delegate_user_principal_name,
        ):
            return True
    return False
