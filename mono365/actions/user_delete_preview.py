"""Confirmation copy for recoverable user deletion."""

from __future__ import annotations

from mono365.actions.plan import ActionPlan, TargetEligibility
from mono365.actions.user_delete_policy import RECOVERY_GUIDANCE, user_type_label


def format_delete_users_confirmation_lines(plan: ActionPlan) -> tuple[str, ...]:
    operator = plan.operator
    operator_line = (
        f"Operator: {operator.display_name} ({operator.user_principal_name})"
    )
    lines = [
        "RECOVERABLE ENTRA USER DELETION",
        operator_line,
        f"Tenant: {plan.tenant_id}",
        (
            f"{plan.eligible_target_count} user(s) will be moved to deleted items "
            "(typically restorable for about 30 days)."
        ),
        "This is not a permanent directory purge.",
        RECOVERY_GUIDANCE,
        "",
        "Targets:",
    ]
    for item in plan.targets:
        target = item.target
        upn = target.user_principal_name or "—"
        name = target.display_name or "—"
        object_id = target.object_id or "—"
        kind = user_type_label(target.live_user)
        status = item.eligibility.value.replace("_", " ")
        lines.append(f"• {name} · {upn} · {object_id} · {kind} · {status}")
        if item.block_reason:
            lines.append(f"  Blocked: {item.block_reason}")
        for warning in item.warnings:
            lines.append(f"  Warning: {warning}")
    return tuple(lines)


def delete_users_confirm_token(plan: ActionPlan) -> str:
    count = plan.eligible_target_count
    noun = "USER" if count == 1 else "USERS"
    return f"DELETE {count} {noun}"
