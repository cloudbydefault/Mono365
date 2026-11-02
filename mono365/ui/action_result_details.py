"""Format Action Center execution result details for compact tables and detail panels."""

from __future__ import annotations

from mono365.actions.definitions import ACTION_DELETE_USERS
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState

_DELETE_USERS_403_PANEL_EXPLANATION = (
    "Microsoft Graph denied deletion. The account may have a privileged "
    "administrator role, or your signed-in account may lack sufficient "
    "authorization. Check Entra → Users → Assigned roles."
)
_DELETE_USERS_403_SUMMARY = (
    "Microsoft Graph refused deletion (HTTP 403). Possible causes: "
    "privileged account role or insufficient operator authorization."
)
_DELETE_DENIED_403_STEP = "Deletion denied · HTTP 403"
_DEFAULT_COMPACT_DETAIL_LENGTH = 48
_DEFAULT_COMPACT_STEP_LENGTH = 36
_COMPACT_STEP_RECOVERY_LABEL = "Recovery guidance"


def default_result_row_index(results: tuple[ActionTargetResult, ...]) -> int:
    if not results:
        return -1
    for outcome in (
        TargetOutcome.FAILED,
        TargetOutcome.BLOCKED,
        TargetOutcome.UNCERTAIN,
    ):
        for index, result in enumerate(results):
            if result.outcome is outcome:
                return index
    return 0


def compact_result_table_detail(
    result: ActionTargetResult,
    *,
    max_length: int = _DEFAULT_COMPACT_DETAIL_LENGTH,
) -> str:
    if result.step_label:
        text = result.step_label
    elif result.safe_error:
        first_line = result.safe_error.splitlines()[0].strip()
        text = first_line or result.safe_error
    else:
        text = "—"
    if len(text) <= max_length:
        return text
    return text[: max_length - 1].rstrip() + "…"


def result_table_step_full_label(result: ActionTargetResult) -> str | None:
    raw = result.step_label or result.requested_change
    if not raw or raw == "—":
        return None
    return raw


def compact_result_table_step(
    result: ActionTargetResult,
    *,
    max_length: int = _DEFAULT_COMPACT_STEP_LENGTH,
) -> str:
    raw = result.step_label or result.requested_change or "—"
    if raw == "—" or len(raw) <= max_length:
        return raw
    if _looks_like_guidance(raw):
        return _COMPACT_STEP_RECOVERY_LABEL
    return raw[: max_length - 1].rstrip() + "…"


def result_details_summary(
    result: ActionTargetResult,
    *,
    action_id: str | None = None,
) -> str | None:
    if _is_delete_users_403(result, action_id=action_id):
        return _DELETE_USERS_403_SUMMARY
    if result.outcome is TargetOutcome.BLOCKED:
        return result.safe_error or "This target was blocked before execution."
    if result.outcome is TargetOutcome.UNCERTAIN:
        return (
            result.safe_error
            or "Microsoft Graph did not confirm the outcome. Verify before retrying."
        )
    if result.outcome is TargetOutcome.FAILED:
        graph, _ = graph_error_and_request_id(result)
        if graph:
            return graph
        body, _, _ = _parse_safe_error(result.safe_error)
        if body:
            if "HTTP 403" in body:
                return (
                    "Microsoft Graph refused this request (HTTP 403). "
                    "Check delegated permissions and operator authorization."
                )
            first_line = body.splitlines()[0].strip()
            return first_line or body
        return "The operation failed for this target."
    if result.outcome is TargetOutcome.SUCCEEDED and result.safe_error:
        first_line = result.safe_error.splitlines()[0].strip()
        return first_line or None
    return None


def format_result_details_body(
    result: ActionTargetResult,
    *,
    action_id: str | None = None,
    device_plan: bool = False,
    exchange_permission_plan: bool = False,
) -> str:
    header_lines = _result_details_header_lines(
        result,
        device_plan=device_plan,
        exchange_permission_plan=exchange_permission_plan,
    )
    lines = [
        *header_lines,
        "",
        f"Outcome: {result.outcome.value}",
        f"Verification: {verification_display(result)}",
    ]
    explanation = result_explanation(result, action_id=action_id)
    if explanation:
        lines.extend(["", "Explanation:", explanation])
    graph_message, request_id = graph_error_and_request_id(result)
    if graph_message:
        lines.extend(["", "Graph error:", graph_message])
    if request_id:
        lines.extend(["", "Request ID:", request_id])
    next_steps = next_step_guidance(result)
    if next_steps:
        lines.extend(["", "Next steps:", next_steps])
    return "\n".join(lines)


def format_result_details_panel(
    result: ActionTargetResult,
    *,
    action_id: str | None = None,
    device_plan: bool = False,
    exchange_permission_plan: bool = False,
) -> str:
    """Full panel text (summary + body) for tests and tooling."""

    summary = result_details_summary(result, action_id=action_id)
    body = format_result_details_body(
        result,
        action_id=action_id,
        device_plan=device_plan,
        exchange_permission_plan=exchange_permission_plan,
    )
    if summary:
        return f"{summary}\n\n{body}"
    return body


def result_explanation(
    result: ActionTargetResult,
    *,
    action_id: str | None = None,
) -> str | None:
    if _is_delete_users_403(result, action_id=action_id):
        return _DELETE_USERS_403_PANEL_EXPLANATION
    body, _, _ = _parse_safe_error(result.safe_error)
    if body:
        return body
    if result.outcome is TargetOutcome.BLOCKED and result.safe_error:
        return result.safe_error
    if result.outcome is TargetOutcome.UNCERTAIN:
        return result.safe_error or (
            "Microsoft Graph did not confirm the outcome. Verify in the admin center "
            "before retrying."
        )
    if result.outcome is TargetOutcome.FAILED and result.safe_error:
        return result.safe_error
    if result.outcome is TargetOutcome.SUCCEEDED and result.safe_error:
        return result.safe_error
    return None


def graph_error_and_request_id(
    result: ActionTargetResult,
) -> tuple[str | None, str | None]:
    _, graph, request_id = _parse_safe_error(result.safe_error)
    if request_id is None and result.request_id:
        request_id = result.request_id
    return graph, request_id


def next_step_guidance(result: ActionTargetResult) -> str | None:
    if result.step_label and _looks_like_guidance(result.step_label):
        return result.step_label
    body, _, _ = _parse_safe_error(result.safe_error)
    if body and "Restore deleted users" in body:
        for line in result.safe_error.splitlines():
            if "Restore deleted users" in line:
                return line.strip()
    if result.outcome is TargetOutcome.UNCERTAIN:
        return (
            result.safe_error
            or "Do not automatically retry. Verify the outcome in Microsoft Entra."
        )
    return None


def verification_display(result: ActionTargetResult) -> str:
    if result.outcome is TargetOutcome.SKIPPED:
        return "Skipped"
    if result.outcome is TargetOutcome.NO_CHANGE:
        label = result.requested_change or result.step_label
        if label == "Already a member":
            return "Already a member"
        if label == "Already not a member":
            return "Already not a member"
        return "Already disabled / no change"
    if result.verification is VerificationState.VERIFIED_SUCCESS:
        return "OK · Verified success"
    if result.verification is VerificationState.ACKNOWLEDGED_DELAYED:
        return "Pending · Accepted — delayed effect"
    if result.verification is VerificationState.VERIFICATION_FAILED:
        return "Failed · Verification failed"
    if result.verification is VerificationState.UNCERTAIN:
        return "Uncertain · not confirmed"
    if result.outcome is TargetOutcome.FAILED:
        return "Failed"
    if result.outcome is TargetOutcome.BLOCKED:
        return "Blocked"
    return result.verification.value


def _result_details_header_lines(
    result: ActionTargetResult,
    *,
    device_plan: bool,
    exchange_permission_plan: bool,
) -> list[str]:
    target = result.target
    if exchange_permission_plan or target.target_type == "exchange_permission":
        from mono365.actions.shared_mailbox_delegation import (
            ExchangePermissionKind,
            permission_label,
        )

        mailbox = target.display_name or target.input_token or "—"
        delegate = (
            target.exchange_delegate_display_name
            or target.user_principal_name
            or "—"
        )
        permission_key = target.exchange_permission_kind or ""
        try:
            permission = permission_label(ExchangePermissionKind(permission_key))
        except ValueError:
            permission = permission_key or "—"
        return [
            f"Shared mailbox: {mailbox}",
            f"Delegate: {delegate}",
            f"Permission: {permission}",
        ]
    if device_plan or target.target_type == "device":
        device_name = target.display_name or target.device_name or target.input_token or "—"
        serial = target.serial_number or "—"
        return [f"Device: {device_name}", f"Serial: {serial}"]
    name = target.display_name or target.input_token or "—"
    upn = target.user_principal_name or "—"
    return [f"User: {name}", f"UPN: {upn}"]


def _is_delete_users_403(
    result: ActionTargetResult,
    *,
    action_id: str | None,
) -> bool:
    if action_id != ACTION_DELETE_USERS:
        return False
    if result.step_label == _DELETE_DENIED_403_STEP:
        return True
    if result.outcome is not TargetOutcome.FAILED:
        return False
    error = result.safe_error or ""
    return "HTTP 403" in error and "Deletion denied by Microsoft Graph" in error


def _parse_safe_error(
    safe_error: str | None,
) -> tuple[str, str | None, str | None]:
    if not safe_error:
        return "", None, None
    body_parts: list[str] = []
    graph: str | None = None
    request_id: str | None = None
    for line in safe_error.splitlines():
        stripped = line.strip()
        if stripped.startswith("Graph: "):
            graph = stripped.removeprefix("Graph: ").strip()
        elif stripped.startswith("Request ID: "):
            request_id = stripped.removeprefix("Request ID: ").strip()
        else:
            body_parts.append(stripped)
    return "\n".join(part for part in body_parts if part).strip(), graph, request_id


def _looks_like_guidance(text: str) -> bool:
    lowered = text.casefold()
    return (
        "restore deleted" in lowered
        or "admin center" in lowered
        or "do not automatically retry" in lowered
    )
