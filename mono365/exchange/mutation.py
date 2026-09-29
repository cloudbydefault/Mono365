"""Exchange Online membership mutations (allow-listed worker operations)."""

from __future__ import annotations

from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.worker import ExchangeWorkerClient, mutation_timeout_s

_RBAC_MESSAGE = (
    "Exchange Online did not permit this membership change. The signed-in "
    "Exchange administrator may not have permission to manage this group "
    "membership."
)


def add_distribution_group_member(
    worker: ExchangeWorkerClient,
    *,
    group_identity: str,
    member_identity: str,
) -> None:
    response = worker.request(
        "add_distribution_group_member",
        {
            "group_identity": group_identity,
            "member_identity": member_identity,
        },
        timeout_s=mutation_timeout_s(),
    )
    if response.ok:
        return
    message = response.error_message or "Exchange membership add failed."
    if response.ambiguity:
        raise ExchangeError(
            message,
            code=response.error_code or "mutation_failed",
            ambiguity=True,
        )
    lowered = message.casefold()
    if "accessdenied" in lowered or "not authorized" in lowered or "403" in lowered:
        raise ExchangePermissionError(_RBAC_MESSAGE, code="permission_denied")
    raise ExchangeError(
        message,
        code=response.error_code or "mutation_failed",
        ambiguity=response.ambiguity,
    )


def remove_distribution_group_member(
    worker: ExchangeWorkerClient,
    *,
    group_identity: str,
    member_identity: str,
) -> None:
    response = worker.request(
        "remove_distribution_group_member",
        {
            "group_identity": group_identity,
            "member_identity": member_identity,
        },
        timeout_s=mutation_timeout_s(),
    )
    if response.ok:
        return
    message = response.error_message or "Exchange membership removal failed."
    if response.ambiguity:
        raise ExchangeError(
            message,
            code=response.error_code or "mutation_failed",
            ambiguity=True,
        )
    lowered = message.casefold()
    if "accessdenied" in lowered or "not authorized" in lowered or "403" in lowered:
        raise ExchangePermissionError(_RBAC_MESSAGE, code="permission_denied")
    raise ExchangeError(
        message,
        code=response.error_code or "mutation_failed",
        ambiguity=response.ambiguity,
    )
