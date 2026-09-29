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
    }
)

_MUTATION_OPERATIONS = frozenset(
    {
        "remove_distribution_group_member",
        "add_distribution_group_member",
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
