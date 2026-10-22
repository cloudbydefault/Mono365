"""Shared workflow phase model and guards for action-oriented UI flows."""

from __future__ import annotations

from enum import Enum

from mono365.actions.plan import ActionStatus


class WorkflowPhase(str, Enum):
    """Operator-visible stages for multi-step production workflows."""

    IDLE = "idle"
    EDITING = "editing"
    PREVIEW = "preview"
    EXECUTING = "executing"
    COMPLETED = "completed"


TERMINAL_ACTION_STATUSES = frozenset(
    {
        ActionStatus.SUCCEEDED,
        ActionStatus.PARTIAL,
        ActionStatus.UNCERTAIN,
        ActionStatus.FAILED,
    }
)


def plan_is_terminal(status: ActionStatus) -> bool:
    return status in TERMINAL_ACTION_STATUSES


def can_release_action_plan(
    *,
    action_busy: bool,
    plan_status: ActionStatus | None,
) -> bool:
    if action_busy:
        return False
    if plan_status is ActionStatus.EXECUTING:
        return False
    return True


def fresh_entry_allowed(*, action_busy: bool, plan_status: ActionStatus | None) -> bool:
    """Whether navigation/command palette may start a clean workflow surface."""

    if action_busy:
        return False
    if plan_status is ActionStatus.EXECUTING:
        return False
    return True


def stale_async_response(
    *,
    operation_generation: int,
    response_generation: int,
) -> bool:
    return response_generation != operation_generation


class WorkflowOperationScope:
    """Per-view generation token; bump to drop late async UI updates."""

    __slots__ = ("generation", "phase")

    def __init__(self) -> None:
        self.generation = 0
        self.phase = WorkflowPhase.IDLE

    def bump(self) -> int:
        self.generation += 1
        return self.generation

    def accept(self, response_generation: int) -> bool:
        return response_generation == self.generation

    def set_phase(self, phase: WorkflowPhase) -> None:
        self.phase = phase
