"""Exchange Online read helpers for distribution list delegation."""

from __future__ import annotations

from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import ExchangeDistributionGroupSearchResult
from mono365.exchange.shared_mailbox_permissions import (
    _parse_delegate_rows,
    permission_list_contains_delegate,
)
from mono365.exchange.worker import ExchangeWorkerClient

_SUPPORTED_TYPES = frozenset(
    {
        "mailuniversaldistributiongroup",
        "mailuniversalsecuritygroup",
    }
)
_DYNAMIC = "dynamicdistributiongroup"
_GROUP_SEARCH_MAX = 25
DYNAMIC_GROUP_UNSUPPORTED = (
    "Dynamic Distribution Groups are not supported in this version."
)


def group_type_label(recipient_type_details: str | None) -> str:
    key = (recipient_type_details or "").casefold()
    if key == "mailuniversalsecuritygroup":
        return "Mail-enabled Security Group"
    if key == "mailuniversaldistributiongroup":
        return "Distribution List"
    if "dynamic" in key:
        return "Dynamic Distribution Group"
    return recipient_type_details or "Unknown"


def is_supported_distribution_group(recipient_type_details: str | None) -> bool:
    return (recipient_type_details or "").casefold() in _SUPPORTED_TYPES


def is_dynamic_distribution_group(recipient_type_details: str | None, *, is_dynamic: bool = False) -> bool:
    if is_dynamic:
        return True
    return (recipient_type_details or "").casefold() == _DYNAMIC


def _parse_distribution_group_rows(
    rows: object,
    *,
    limit: int | None = None,
    include_dynamic: bool = True,
) -> tuple[ExchangeDistributionGroupSearchResult, ...]:
    if not isinstance(rows, list):
        return ()
    results: list[ExchangeDistributionGroupSearchResult] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        recipient_type = str(row.get("recipient_type_details") or "")
        dynamic = bool(row.get("is_dynamic")) or is_dynamic_distribution_group(
            recipient_type
        )
        if dynamic:
            if not include_dynamic:
                continue
        elif not is_supported_distribution_group(recipient_type):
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
            ExchangeDistributionGroupSearchResult(
                exchange_identity=exchange_identity,
                display_name=str(row.get("display_name") or exchange_identity),
                alias=(str(row.get("alias")) if row.get("alias") else None),
                primary_smtp_address=(
                    str(row.get("primary_smtp_address"))
                    if row.get("primary_smtp_address")
                    else None
                ),
                external_directory_object_id=object_id or None,
                recipient_type_details=recipient_type,
                is_dir_synced=bool(row.get("is_dir_synced")),
                is_dynamic=dynamic,
            )
        )
        if limit is not None and len(results) >= limit:
            break
    return tuple(results)


def search_distribution_groups(
    worker: ExchangeWorkerClient,
    query: str,
    *,
    limit: int = _GROUP_SEARCH_MAX,
) -> tuple[ExchangeDistributionGroupSearchResult, ...]:
    needle = query.strip()
    if not needle:
        raise ValueError("Enter at least 2 characters.")
    if len(needle) < 2:
        raise ValueError("Enter at least 2 characters.")
    cap = max(1, min(int(limit), _GROUP_SEARCH_MAX))
    response = worker.request(
        "search_distribution_groups",
        {"query": needle, "limit": cap},
        timeout_s=60.0,
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Distribution lists could not be searched.",
            code=response.error_code or "distribution_group_search_failed",
            ambiguity=response.ambiguity,
        )
    return _parse_distribution_group_rows(
        response.result.get("groups"),
        limit=cap,
        include_dynamic=True,
    )


def list_distribution_groups(
    worker: ExchangeWorkerClient,
) -> tuple[ExchangeDistributionGroupSearchResult, ...]:
    response = worker.request("list_distribution_groups", {}, timeout_s=120.0)
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Distribution lists could not be loaded.",
            code=response.error_code or "distribution_group_list_failed",
            ambiguity=response.ambiguity,
        )
    return _parse_distribution_group_rows(
        response.result.get("groups"),
        limit=None,
        include_dynamic=False,
    )


def fetch_distribution_group_send_on_behalf_delegates(
    worker: ExchangeWorkerClient,
    group_identity: str,
):
    response = worker.request(
        "get_distribution_group_send_on_behalf_permissions",
        {"identity": group_identity},
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Send on Behalf permissions could not be read.",
            code=response.error_code or "send_on_behalf_read_failed",
            ambiguity=response.ambiguity,
        )
    return _parse_delegate_rows(response.result.get("delegates"))


def verify_recipient_send_as_for_delegate(
    worker: ExchangeWorkerClient,
    *,
    recipient_identity: str,
    delegate_exchange_identity: str,
) -> bool | None:
    response = worker.request(
        "verify_recipient_send_as_permission",
        {
            "identity": recipient_identity,
            "trustee_identity": delegate_exchange_identity,
        },
    )
    if not response.ok or response.result is None:
        return None
    return bool(response.result.get("granted"))


def verify_distribution_group_send_on_behalf_for_delegate(
    worker: ExchangeWorkerClient,
    *,
    group_identity: str,
    delegate_exchange_identity: str,
    delegate_object_id: str | None,
    delegate_primary_smtp: str | None,
    delegate_user_principal_name: str | None = None,
) -> bool | None:
    response = worker.request(
        "verify_distribution_group_send_on_behalf_delegate",
        {"identity": group_identity},
    )
    if not response.ok or response.result is None:
        return None
    rows = _parse_delegate_rows(response.result.get("delegates"))
    return permission_list_contains_delegate(
        rows,
        delegate_exchange_identity=delegate_exchange_identity,
        delegate_object_id=delegate_object_id,
        delegate_primary_smtp=delegate_primary_smtp,
        delegate_user_principal_name=delegate_user_principal_name,
    )
