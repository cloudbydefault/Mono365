"""Typed EXCHANGE PERMISSIONS confirmation and audit fields."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QLineEdit, QPushButton

from mono365.actions.audit import ActionAuditStore
from mono365.actions.definitions import ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS
from mono365.actions.models import RiskLevel
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.shared_mailbox_delegation import (
    CONFIRMATION_TOKEN,
    REMOVAL_WARNING,
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.shared_mailbox_delegation_preview import (
    plan_targets_for_scope,
    shared_mailbox_confirmation_summary,
)
from mono365.graph.models import OperatorIdentity
from mono365.ui.action_workflow import ActionConfirmDialog
from tests.shared_mailbox_delegation_fakes import (
    TENANT,
    FakeWorker,
    delegate,
    grant_changes,
    mailbox,
    mutation,
    pair_map,
    seed_standard,
)
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
)
from tests.shared_mailbox_delegation_fakes import (
    GENERATION,
    FakeExchange,
)

NOW = datetime(2026, 10, 1, 12, 0)
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _scope():
    worker = FakeWorker()
    seed_standard(worker)
    changes = grant_changes(
        send_as=ExchangePermissionOperation.REMOVE,
        behalf=ExchangePermissionOperation.NO_CHANGE,
    )
    worker.send_as["support"] = ["alex@contoso.com"]
    prepared = build_shared_mailbox_delegation_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=(mailbox(),),
        delegates=(delegate(),),
        requested_by_pair=pair_map((mailbox(),), (delegate(),), changes),
    )
    assert prepared.scope is not None
    return prepared.scope


def _plan(scope) -> ActionPlan:
    return ActionPlan(
        operation_id="op-ex",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        action_label="Manage shared mailbox permissions",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=plan_targets_for_scope(scope),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )


def _yes(dialog: ActionConfirmDialog) -> QPushButton:
    box = dialog.findChild(QDialogButtonBox)
    return box.button(QDialogButtonBox.StandardButton.Yes)


def test_confirmation_token_and_counts(qapp) -> None:
    scope = _scope()
    dialog = ActionConfirmDialog(
        _plan(scope),
        shared_mailbox_delegation_confirmation=shared_mailbox_confirmation_summary(scope),
    )
    labels = "\n".join(widget.text() for widget in dialog.findChildren(QLabel))
    assert "1 permission change" in labels or "2 permission change" in labels
    assert "1 shared mailbox" in labels
    assert "1 delegate" in labels
    assert "Grant Full Access: 1" in labels
    assert "Remove Send As: 1" in labels
    assert REMOVAL_WARNING in labels
    execute = _yes(dialog)
    typed = dialog.findChild(QLineEdit)
    assert execute.isEnabled() is False
    typed.setText("")
    assert execute.isEnabled() is False
    typed.setText("exchange permissions")
    assert execute.isEnabled() is False
    typed.setText("EXCHANGE PERMISSIONS ")
    assert execute.isEnabled() is False
    typed.setText(CONFIRMATION_TOKEN)
    assert execute.isEnabled() is True


def test_audit_exchange_fields_and_old_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    path.write_text(
        json.dumps(
            {
                "operation_id": "op-old",
                "action_id": "identity.revoke_sessions",
                "action_label": "Revoke user sessions",
                "tenant_id": TENANT,
                "operator_object_id": OPERATOR,
                "operator_upn": "admin@example.test",
                "started_at": NOW.isoformat(),
                "completed_at": NOW.isoformat(),
                "target_object_id": "user-1",
                "target_upn": "user@example.test",
                "target_display_name": "User",
                "origin": "manual_live",
                "pre_state": "active",
                "requested_change": "revoke",
                "outcome": "succeeded",
                "verification": "verified_success",
                "safe_error": None,
                "request_id": "rid",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    store = ActionAuditStore(path)
    old = store.recent()
    assert old[0].service is None
    assert old[0].exchange_resource_type is None

    item = mutation(
        ExchangePermissionKind.FULL_ACCESS,
        ExchangePermissionOperation.GRANT,
        auto_mapping=True,
    )
    target = ActionPlanTarget(
        target=__import__(
            "tests.shared_mailbox_delegation_fakes", fromlist=["action_target_for"]
        ).action_target_for(item),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="Resolved",
        current_state="Not granted",
        planned_change="Grant",
    ).target
    plan = ActionPlan(
        operation_id="op-ex",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        action_label="Manage shared mailbox permissions",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.SUCCEEDED,
        required_capabilities=frozenset(),
    )
    execution = ActionExecutionResult(
        operation_id="op-ex",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                pre_state="Full Access: Not granted",
                requested_change="Grant Full Access",
            ),
        ),
        completed_at=NOW,
    )
    store.append_execution(plan, execution)
    rows = store.recent()
    fresh = [row for row in rows if row.operation_id == "op-ex"][0]
    assert fresh.service == "exchange_online"
    assert fresh.exchange_resource_type == "shared_mailbox"
    assert fresh.exchange_resource_identity == "support"
    assert fresh.delegate_identity == "alex@contoso.com"
    assert fresh.permission_type == "full_access"
    assert fresh.pre_state == "Full Access: Not granted"
    assert fresh.requested_change == "Grant Full Access"
