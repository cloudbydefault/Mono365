"""Exchange Online permission mutations (allow-listed worker operations)."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.exchange.errors import ExchangeError, ExchangePermissionError
from mono365.exchange.safe_errors import sanitize_exchange_error
from mono365.exchange.worker import ExchangeWorkerClient, mutation_timeout_s

_RBAC_MESSAGE = (
    "Exchange Online did not permit this permission change. The signed-in "
    "Exchange administrator may not have permission to modify this delegation."
)


@dataclass(frozen=True, slots=True)
class ExchangePermissionMutationAck:
    request_id: str | None
    warnings: tuple[str, ...]
    target_identity: str | None = None
    delegate_identity: str | None = None


def _parse_mutation_ack(response) -> ExchangePermissionMutationAck:
    result = response.result if isinstance(response.result, dict) else {}
    warnings: list[str] = []
    raw_warnings = result.get("warnings")
    if isinstance(raw_warnings, list):
        for item in raw_warnings:
            if not item:
                continue
            warnings.append(sanitize_exchange_error(str(item)))
    return ExchangePermissionMutationAck(
        request_id=response.request_id,
        warnings=tuple(warnings),
        target_identity=(
            str(result.get("target_identity"))
            if result.get("target_identity")
            else None
        ),
        delegate_identity=(
            str(result.get("delegate_identity"))
            if result.get("delegate_identity")
            else None
        ),
    )


def execute_permission_mutation(
    worker: ExchangeWorkerClient,
    operation: str,
    arguments: dict,
) -> ExchangePermissionMutationAck:
    response = worker.request(
        operation,
        arguments,
        timeout_s=mutation_timeout_s(),
    )
    if not response.ok:
        _raise_from_response(response)
    return _parse_mutation_ack(response)


def _raise_from_response(response) -> None:
    message = response.error_message or "Exchange permission mutation failed."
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


def grant_distribution_group_send_on_behalf(
    worker: ExchangeWorkerClient,
    *,
    group_identity: str,
    delegate_identity: str,
) -> None:
    execute_permission_mutation(
        worker,
        "grant_distribution_group_send_on_behalf",
        {
            "group_identity": group_identity,
            "delegate_identity": delegate_identity,
        },
    )


def remove_distribution_group_send_on_behalf(
    worker: ExchangeWorkerClient,
    *,
    group_identity: str,
    delegate_identity: str,
) -> None:
    execute_permission_mutation(
        worker,
        "remove_distribution_group_send_on_behalf",
        {
            "group_identity": group_identity,
            "delegate_identity": delegate_identity,
        },
    )


def grant_mailbox_full_access(
    worker: ExchangeWorkerClient,
    *,
    mailbox_identity: str,
    delegate_identity: str,
    auto_mapping: bool,
) -> None:
    response = worker.request(
        "grant_mailbox_full_access",
        {
            "mailbox_identity": mailbox_identity,
            "delegate_identity": delegate_identity,
            "auto_mapping": auto_mapping,
        },
        timeout_s=mutation_timeout_s(),
    )
    if response.ok:
        return
    _raise_from_response(response)


def remove_mailbox_full_access(
    worker: ExchangeWorkerClient,
    *,
    mailbox_identity: str,
    delegate_identity: str,
) -> None:
    response = worker.request(
        "remove_mailbox_full_access",
        {
            "mailbox_identity": mailbox_identity,
            "delegate_identity": delegate_identity,
        },
        timeout_s=mutation_timeout_s(),
    )
    if response.ok:
        return
    _raise_from_response(response)


def grant_recipient_send_as(
    worker: ExchangeWorkerClient,
    *,
    mailbox_identity: str | None = None,
    recipient_identity: str | None = None,
    delegate_identity: str,
) -> None:
    identity = recipient_identity or mailbox_identity
    if not identity:
        raise ValueError("recipient_identity is required.")
    execute_permission_mutation(
        worker,
        "grant_recipient_send_as",
        {
            "mailbox_identity": identity,
            "delegate_identity": delegate_identity,
        },
    )


def remove_recipient_send_as(
    worker: ExchangeWorkerClient,
    *,
    mailbox_identity: str | None = None,
    recipient_identity: str | None = None,
    delegate_identity: str,
) -> None:
    identity = recipient_identity or mailbox_identity
    if not identity:
        raise ValueError("recipient_identity is required.")
    execute_permission_mutation(
        worker,
        "remove_recipient_send_as",
        {
            "mailbox_identity": identity,
            "delegate_identity": delegate_identity,
        },
    )


def grant_mailbox_send_on_behalf(
    worker: ExchangeWorkerClient,
    *,
    mailbox_identity: str,
    delegate_identity: str,
) -> None:
    response = worker.request(
        "grant_mailbox_send_on_behalf",
        {
            "mailbox_identity": mailbox_identity,
            "delegate_identity": delegate_identity,
        },
        timeout_s=mutation_timeout_s(),
    )
    if response.ok:
        return
    _raise_from_response(response)


def remove_mailbox_send_on_behalf(
    worker: ExchangeWorkerClient,
    *,
    mailbox_identity: str,
    delegate_identity: str,
) -> None:
    response = worker.request(
        "remove_mailbox_send_on_behalf",
        {
            "mailbox_identity": mailbox_identity,
            "delegate_identity": delegate_identity,
        },
        timeout_s=mutation_timeout_s(),
    )
    if response.ok:
        return
    _raise_from_response(response)
