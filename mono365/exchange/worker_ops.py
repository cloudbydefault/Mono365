"""Fixed allow-list of Exchange worker operations and classification."""

from __future__ import annotations

from enum import Enum


class ExchangeWorkerOperationKind(str, Enum):
    READ = "read"
    MUTATION = "mutation"


_READ_OPERATIONS = frozenset(
    {
        "probe_environment",
        "import_module",
        "connect_exchange",
        "get_connection_information",
        "disconnect_exchange",
        "get_distribution_group",
        "get_distribution_group_members",
        "list_shared_mailboxes",
        "get_recipient",
        "search_delegate_recipients",
        "get_mailbox_full_access_permissions",
        "get_recipient_send_as_permissions",
        "get_mailbox_send_on_behalf_permissions",
        "search_distribution_groups",
        "list_distribution_groups",
        "get_distribution_group_send_on_behalf_permissions",
        "verify_recipient_send_as_permission",
        "verify_distribution_group_send_on_behalf_delegate",
    }
)

_MUTATION_OPERATIONS = frozenset(
    {
        "remove_distribution_group_member",
        "add_distribution_group_member",
        "grant_mailbox_full_access",
        "remove_mailbox_full_access",
        "grant_recipient_send_as",
        "remove_recipient_send_as",
        "grant_mailbox_send_on_behalf",
        "remove_mailbox_send_on_behalf",
        "grant_distribution_group_send_on_behalf",
        "remove_distribution_group_send_on_behalf",
    }
)

_ALL_OPERATIONS = _READ_OPERATIONS | _MUTATION_OPERATIONS


def classify_worker_operation(operation: str) -> ExchangeWorkerOperationKind:
    if operation in _MUTATION_OPERATIONS:
        return ExchangeWorkerOperationKind.MUTATION
    if operation in _READ_OPERATIONS:
        return ExchangeWorkerOperationKind.READ
    raise ValueError(f"Unknown Exchange worker operation: {operation}")


def is_known_worker_operation(operation: str) -> bool:
    return operation in _ALL_OPERATIONS
