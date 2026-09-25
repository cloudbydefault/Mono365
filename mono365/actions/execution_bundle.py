"""Captured execution context to avoid Graph session races."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.ephemeral import EphemeralCredential
from mono365.actions.plan import ActionExecutionResult, ActionPlan
from mono365.graph.models import GraphSession
from mono365.graph.auth_operations import GraphAuthOperations
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers


@dataclass(frozen=True, slots=True)
class BoundActionExecution:
    plan: ActionPlan
    session: GraphSession
    graph_generation: int
    mutation: GraphMutationClient
    users: GraphUsers
    auth_ops: GraphAuthOperations
    password_reset_by_target: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class ActionExecutionOutcome:
    plan: ActionPlan
    execution: ActionExecutionResult
    audit_warning: str | None = None
    ephemeral_credentials: tuple[EphemeralCredential, ...] = ()
