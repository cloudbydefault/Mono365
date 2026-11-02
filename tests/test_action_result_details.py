"""Tests for Action Center result detail formatting."""

from mono365.actions.definitions import ACTION_DELETE_USERS
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_delete_policy import RECOVERY_GUIDANCE
from mono365.ui.action_result_details import (
    compact_result_table_detail,
    compact_result_table_step,
    default_result_row_index,
    format_result_details_body,
    format_result_details_panel,
    result_details_summary,
    result_explanation,
    result_table_step_full_label,
)

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _target(**kwargs) -> ActionTarget:
    defaults = {
        "target_type": "user",
        "object_id": TARGET,
        "display_name": "Target User",
        "user_principal_name": "target@contoso.com",
        "origin": ActionTargetOrigin.MANUAL_LIVE,
    }
    defaults.update(kwargs)
    return ActionTarget(**defaults)


def _delete_403_result(**kwargs) -> ActionTargetResult:
    safe_error = (
        "Deletion denied by Microsoft Graph (HTTP 403). This account may have a "
        "privileged administrator role, or your signed-in account may lack the "
        "permissions required to delete it. Check the target account under "
        "Microsoft Entra → Users → Assigned roles. This user was not deleted.\n"
        "Graph: Insufficient privileges to complete the operation.\n"
        "Request ID: req-403"
    )
    defaults = {
        "target": _target(),
        "outcome": TargetOutcome.FAILED,
        "verification": VerificationState.NOT_APPLICABLE,
        "safe_error": safe_error,
        "request_id": "req-403",
        "step_label": "Deletion denied · HTTP 403",
    }
    defaults.update(kwargs)
    return ActionTargetResult(**defaults)


def test_default_result_row_prefers_failed_then_blocked_then_uncertain() -> None:
    success = ActionTargetResult(
        target=_target(object_id="1"),
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
    )
    failed = ActionTargetResult(
        target=_target(object_id="2"),
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error="failed",
    )
    uncertain = ActionTargetResult(
        target=_target(object_id="3"),
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error="maybe",
    )
    assert default_result_row_index((success, failed, uncertain)) == 1
    assert default_result_row_index((success, uncertain)) == 1
    assert default_result_row_index((success,)) == 0


def test_compact_detail_uses_step_label_and_truncates() -> None:
    result = _delete_403_result()
    assert compact_result_table_detail(result) == "Deletion denied · HTTP 403"
    long = ActionTargetResult(
        target=_target(),
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error="x" * 80,
    )
    compact = compact_result_table_detail(long, max_length=20)
    assert compact.endswith("…")
    assert len(compact) == 20


def test_compact_step_keeps_short_labels_and_shortens_recovery_guidance() -> None:
    denied = _delete_403_result()
    assert compact_result_table_step(denied) == "Deletion denied · HTTP 403"
    recovery = ActionTargetResult(
        target=_target(),
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        step_label=RECOVERY_GUIDANCE,
    )
    assert compact_result_table_step(recovery) == "Recovery guidance"
    assert result_table_step_full_label(recovery) == RECOVERY_GUIDANCE
    panel = format_result_details_panel(recovery, action_id=ACTION_DELETE_USERS)
    assert RECOVERY_GUIDANCE in panel


def test_details_panel_uses_device_and_exchange_headers() -> None:
    device = ActionTargetResult(
        target=ActionTarget(
            target_type="device",
            object_id="dev-1",
            display_name="Laptop",
            user_principal_name=None,
            origin=ActionTargetOrigin.MANUAL_LIVE,
            serial_number="SN123",
        ),
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
    )
    device_panel = format_result_details_panel(device, device_plan=True)
    assert device_panel.startswith("Device: Laptop")
    assert "Serial: SN123" in device_panel
    assert "User:" not in device_panel

    exchange = ActionTargetResult(
        target=ActionTarget(
            target_type="exchange_permission",
            object_id=None,
            display_name="Support",
            user_principal_name="alex@example.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
            exchange_delegate_display_name="Alex Wilber",
            exchange_permission_kind="full_access",
        ),
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
    )
    exchange_panel = format_result_details_panel(
        exchange,
        exchange_permission_plan=True,
    )
    assert "Shared mailbox: Support" in exchange_panel
    assert "Delegate: Alex Wilber" in exchange_panel
    assert "Permission: Full Access" in exchange_panel
    assert "UPN:" not in exchange_panel


def test_delete_403_summary_and_body_split() -> None:
    result = _delete_403_result()
    summary = result_details_summary(result, action_id=ACTION_DELETE_USERS)
    assert summary is not None
    assert "Microsoft Graph refused deletion (HTTP 403)" in summary
    assert "Possible causes" in summary
    body = format_result_details_body(result, action_id=ACTION_DELETE_USERS)
    assert "Assigned roles" in body
    assert summary not in body.splitlines()[0:3]
    combined = format_result_details_panel(result, action_id=ACTION_DELETE_USERS)
    assert summary in combined


def test_delete_403_panel_emphasizes_authorization_without_role_claim() -> None:
    result = _delete_403_result()
    panel = format_result_details_panel(result, action_id=ACTION_DELETE_USERS)
    assert "Microsoft Graph denied deletion" in panel
    assert "may have a privileged administrator role" in panel
    assert "Assigned roles" in panel
    assert "Graph error:" in panel
    assert "Insufficient privileges to complete the operation." in panel
    assert "Request ID:" in panel
    assert "req-403" in panel
    assert "Global Administrator" not in panel
    explanation = result_explanation(result, action_id=ACTION_DELETE_USERS)
    assert explanation is not None
    assert "may have a privileged administrator role" in explanation
    assert " is a Global Administrator" not in explanation
