"""Global execution gate and backend invariants for manage memberships."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    all_scope_items,
)
from mono365.actions.offboarding_inventory import GroupMembershipAction
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.discovery import fetch_distribution_group
from mono365.exchange.errors import ExchangeError
from mono365.exchange.group_validation import validate_exchange_group_for_membership_change
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.group_membership_read import read_classified_group_metadata
from mono365.graph.users import GraphUsers
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add


_GRAPH_ERRORS = (
    GraphNotConnectedError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)

_TARGET_SET_MISMATCH = (
    "Action targets no longer match the frozen membership scope. "
    "No memberships were modified."
)


@dataclass(frozen=True, slots=True)
class GlobalExecutionGateResult:
    block_message: str | None
    ordered_targets: tuple[ActionTarget, ...]
    user_upn_by_id: tuple[tuple[str, str | None], ...] = ()

    def upn_map(self) -> dict[str, str | None]:
        return dict(self.user_upn_by_id)


def frozen_backend_matches_classification(
    item: GroupMembershipManagementItem,
    classified,
) -> bool:
    eligibility = copy_eligibility_for_add(classified)
    if item.backend is GroupMembershipBackend.GRAPH:
        return eligibility is GroupCopyEligibility.GRAPH_COPYABLE
    if item.backend is GroupMembershipBackend.EXCHANGE:
        return eligibility is GroupCopyEligibility.EXCHANGE_MANAGED
    return False


def run_global_execution_gate(
    scope: GroupMembershipManagementScope,
    targets: tuple[ActionTarget, ...],
    users: GraphUsers,
    client: GraphClient,
    *,
    session_tenant_id: str,
    exchange: ExchangeSessionService | None,
) -> GlobalExecutionGateResult:
    """Validate the full frozen scope; return ordered targets and UPNs or a block message."""
    ordered_for_results = ordered_action_targets(scope, targets)

    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return GlobalExecutionGateResult(
            "Authenticated tenant does not match the frozen manage scope.",
            ordered_for_results,
        )

    set_error = validate_execution_target_set(scope, targets)
    if set_error is not None:
        return GlobalExecutionGateResult(set_error, ordered_for_results)

    target_by_id = {
        target.object_id.casefold(): target
        for target in targets
        if target.object_id is not None
    }
    ordered_targets = tuple(
        target_by_id[frozen.object_id.casefold()] for frozen in scope.targets
    )

    user_upn_entries: list[tuple[str, str | None]] = []
    for frozen in scope.targets:
        action_target = target_by_id[frozen.object_id.casefold()]
        object_id = action_target.object_id
        assert object_id is not None
        try:
            live = users.get(object_id)
        except GraphNotFoundError:
            return GlobalExecutionGateResult(
                "A target user is no longer available in the connected tenant.",
                ordered_for_results,
            )
        except _GRAPH_ERRORS as error:
            if isinstance(error, GraphPermissionError):
                return GlobalExecutionGateResult(
                    error.details.message,
                    ordered_for_results,
                )
            if isinstance(error, GraphRequestError):
                return GlobalExecutionGateResult(
                    error.details.message,
                    ordered_for_results,
                )
            if isinstance(error, GraphNetworkError):
                message = (
                    error.details.message
                    or "Could not verify target users before membership changes."
                )
                return GlobalExecutionGateResult(message, ordered_for_results)
            return GlobalExecutionGateResult(str(error), ordered_for_results)
        if live.id.casefold() != object_id.casefold():
            return GlobalExecutionGateResult(
                "A target user's object ID changed before execution.",
                ordered_for_results,
            )
        user_upn_entries.append(
            (frozen.object_id.casefold(), live.user_principal_name or live.mail)
        )

    for item in all_scope_items(scope):
        classified = read_classified_group_metadata(client, item.group_id)
        if classified is None:
            return GlobalExecutionGateResult(
                "A selected group is no longer available.",
                ordered_for_results,
            )
        if classified.is_role_assignable:
            return GlobalExecutionGateResult(
                "A selected group is role-assignable and cannot be managed here.",
                ordered_for_results,
            )
        if classified.action is GroupMembershipAction.PROTECTED:
            reason = classified.protection_reason or "protected"
            return GlobalExecutionGateResult(
                f"A selected group is no longer manageable ({reason}).",
                ordered_for_results,
            )
        if not frozen_backend_matches_classification(item, classified):
            return GlobalExecutionGateResult(
                "A selected group's management backend changed after preview. "
                "No memberships were modified.",
                ordered_for_results,
            )
        if item.backend is GroupMembershipBackend.GRAPH:
            if copy_eligibility_for_add(classified) is not GroupCopyEligibility.GRAPH_COPYABLE:
                return GlobalExecutionGateResult(
                    "A selected Graph group is no longer manageable.",
                    ordered_for_results,
                )

    needs_exchange = any(
        item.backend is GroupMembershipBackend.EXCHANGE for item in all_scope_items(scope)
    )
    if needs_exchange:
        if exchange is None or not exchange.verify_connection_active():
            return GlobalExecutionGateResult(
                "Exchange Online is not connected. No memberships were modified.",
                ordered_for_results,
            )
        if not exchange.ensure_connected_for_tenant(scope.tenant_id):
            return GlobalExecutionGateResult(
                "Exchange Online tenant does not match the frozen scope. "
                "No memberships were modified.",
                ordered_for_results,
            )
        worker = exchange.worker_client()
        for item in all_scope_items(scope):
            if item.backend is not GroupMembershipBackend.EXCHANGE:
                continue
            identity = item.exchange_canonical_identity or item.exchange_primary_smtp
            if not identity:
                return GlobalExecutionGateResult(
                    "An Exchange group has no usable identity for validation.",
                    ordered_for_results,
                )
            try:
                snapshot = fetch_distribution_group(worker, identity)
            except ExchangeError as error:
                return GlobalExecutionGateResult(error.message, ordered_for_results)
            block = validate_exchange_group_for_membership_change(
                snapshot,
                frozen_graph_group_id=item.group_id,
                frozen_exchange_kind=item.exchange_group_kind,
            )
            if block:
                return GlobalExecutionGateResult(block, ordered_for_results)

    return GlobalExecutionGateResult(
        None,
        ordered_targets,
        tuple(user_upn_entries),
    )


def validate_execution_target_set(
    scope: GroupMembershipManagementScope,
    targets: tuple[ActionTarget, ...],
) -> str | None:
    frozen_ids = {value.object_id.casefold() for value in scope.targets}
    seen: set[str] = set()
    execution_ids: set[str] = set()
    for action_target in targets:
        object_id = action_target.object_id
        if object_id is None:
            return _TARGET_SET_MISMATCH
        key = object_id.casefold()
        if key in seen:
            return _TARGET_SET_MISMATCH
        seen.add(key)
        execution_ids.add(key)
    if execution_ids != frozen_ids:
        return _TARGET_SET_MISMATCH
    return None


def ordered_action_targets(
    scope: GroupMembershipManagementScope,
    targets: tuple[ActionTarget, ...],
) -> tuple[ActionTarget, ...]:
    """Scope-order targets for blocked results; synthetic rows when execution set is incomplete."""
    by_id = {
        target.object_id.casefold(): target
        for target in targets
        if target.object_id is not None
    }
    ordered: list[ActionTarget] = []
    for frozen in scope.targets:
        key = frozen.object_id.casefold()
        if key in by_id:
            ordered.append(by_id[key])
            continue
        ordered.append(
            ActionTarget(
                target_type="user",
                object_id=frozen.object_id,
                display_name=frozen.display_name,
                user_principal_name=frozen.user_principal_name,
                origin=ActionTargetOrigin.SNAPSHOT,
                live_user=None,
            )
        )
    return tuple(ordered)
