"""Regression tests for resilient ActionAuditStore.recent() parsing."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import ActionAuditStore, AuditRecord, _audit_record_from_payload
from mono365.actions.definitions import ACTION_CREATE_TAP
from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.actions.execution_bundle import ActionExecutionOutcome
from mono365.actions.models import RiskLevel
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionStatus,
)
from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.models import OperatorIdentity
from mono365.ui.main_window import MainWindow

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 31, 12, 0)
SECRET = "SUPER-SECRET-TAP-VALUE-MUST-NOT-LOG"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _valid_payload(*, operation_id: str = "op-1") -> dict[str, object]:
    record = AuditRecord(
        operation_id=operation_id,
        action_id=ACTION_CREATE_TAP,
        action_label="Create TAP",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        operator_upn="admin@example.test",
        started_at=NOW.isoformat(),
        completed_at=NOW.isoformat(),
        target_object_id=TARGET,
        target_upn="user@example.test",
        target_display_name="User",
        origin="snapshot",
        pre_state="Ready",
        requested_change="Create TAP",
        outcome="succeeded",
        verification="verified_success",
        safe_error=None,
        request_id="req-1",
    )
    return asdict(record)


def _write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_valid_audit_record_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    payload = _valid_payload()
    _write_lines(path, [json.dumps(payload, separators=(",", ":"))])
    store = ActionAuditStore(path)
    rows = store.recent()
    assert len(rows) == 1
    assert rows[0].operation_id == "op-1"
    assert _audit_record_from_payload(payload) == rows[0]


def test_empty_object_then_valid_record(tmp_path: Path, caplog) -> None:
    path = tmp_path / "audit.jsonl"
    valid = json.dumps(_valid_payload(operation_id="op-valid"), separators=(",", ":"))
    _write_lines(path, ["{}", valid])
    with caplog.at_level(logging.WARNING):
        rows = ActionAuditStore(path).recent()
    assert len(rows) == 1
    assert rows[0].operation_id == "op-valid"
    assert any(
        "line 1: invalid_audit_record" in message.replace(" ", "")
        or ("line 1" in message and "invalid_audit_record" in message)
        for message in caplog.messages
    )


def test_valid_record_then_malformed_json(tmp_path: Path, caplog) -> None:
    path = tmp_path / "audit.jsonl"
    valid = json.dumps(_valid_payload(operation_id="op-valid"), separators=(",", ":"))
    _write_lines(path, [valid, "{not-json"])
    with caplog.at_level(logging.WARNING):
        rows = ActionAuditStore(path).recent()
    assert len(rows) == 1
    assert rows[0].operation_id == "op-valid"
    assert any("malformed_json" in message for message in caplog.messages)


def test_non_dictionary_json_entry_skipped(tmp_path: Path, caplog) -> None:
    path = tmp_path / "audit.jsonl"
    valid = json.dumps(_valid_payload(operation_id="op-valid"), separators=(",", ":"))
    _write_lines(path, ["[]", valid])
    with caplog.at_level(logging.WARNING):
        rows = ActionAuditStore(path).recent()
    assert len(rows) == 1
    assert any("non_object" in message for message in caplog.messages)


def test_legacy_optional_fields_missing(tmp_path: Path) -> None:
    payload = _valid_payload()
    for optional in (
        "input_token",
        "target_type",
        "target_serial_number",
        "service",
        "exchange_resource_type",
        "exchange_resource_identity",
        "delegate_identity",
        "permission_type",
    ):
        payload.pop(optional, None)
    assert _audit_record_from_payload(payload) is not None
    path = tmp_path / "audit.jsonl"
    _write_lines(path, [json.dumps(payload, separators=(",", ":"))])
    assert ActionAuditStore(path).recent()[0].service is None


def test_extra_unknown_keys_ignored(tmp_path: Path) -> None:
    payload = _valid_payload(operation_id="op-extra")
    payload["future_schema_field"] = "harmless"
    path = tmp_path / "audit.jsonl"
    _write_lines(path, [json.dumps(payload, separators=(",", ":"))])
    rows = ActionAuditStore(path).recent()
    assert rows[0].operation_id == "op-extra"


def test_recent_returns_newest_fifty_valid_records(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    lines: list[str] = []
    for index in range(55):
        payload = _valid_payload(operation_id=f"op-{index:03d}")
        lines.append(json.dumps(payload, separators=(",", ":")))
    lines.insert(10, "{}")
    lines.insert(30, "not-json")
    _write_lines(path, lines)
    rows = ActionAuditStore(path).recent(limit=50)
    assert len(rows) == 50
    assert rows[0].operation_id == "op-054"
    assert rows[-1].operation_id == "op-005"


def test_logs_never_include_raw_payload_or_secrets(tmp_path: Path, caplog) -> None:
    path = tmp_path / "audit.jsonl"
    poison = json.dumps({"secret_value": SECRET, "operation_id": "partial-only"})
    _write_lines(path, [poison, json.dumps(_valid_payload(), separators=(",", ":"))])
    with caplog.at_level(logging.WARNING):
        ActionAuditStore(path).recent()
    joined = "\n".join(caplog.messages)
    assert SECRET not in joined
    assert "partial-only" not in joined


def test_reported_traceback_scenario_no_longer_raises(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    _write_lines(path, ["{}", json.dumps(_valid_payload(), separators=(",", ":"))])
    rows = ActionAuditStore(path).recent()
    assert rows
    assert _audit_record_from_payload({}) is None


def test_credential_dialog_shown_when_activity_refresh_raises(
    qapp,
    monkeypatch,
) -> None:
    window = MainWindow.__new__(MainWindow)
    window._mark_workflow_completed = MagicMock()
    window._refresh_action_center = MagicMock()
    window._activity_view = MagicMock()
    window._activity_view.refresh.side_effect = TypeError(
        "AuditRecord.__init__() missing 18 required positional arguments"
    )
    window._action_flow = MagicMock()
    window._action_flow.clear_ephemeral_credentials = MagicMock()
    window._graph_controller = MagicMock()
    window._graph_controller.service.auth_mode = GraphAuthMode.DEPLOYMENT
    window._graph_controller.service.session = MagicMock()
    window._tap_cleanup_store = MagicMock()
    window._tap_cleanup_registration = MagicMock()
    window._exchange_studio = MagicMock()
    window._dl_membership_studio = MagicMock()
    window._studio_owns_operation = MagicMock(return_value=False)
    window._dl_membership_owns_operation = MagicMock(return_value=False)

    captured: list[tuple[EphemeralCredential, ...]] = []

    class _StubCredentialDialog:
        def __init__(self, credentials, *_args, **_kwargs) -> None:
            captured.append(tuple(credentials))

        def exec(self) -> int:
            return 0

        def deleteLater(self) -> None:
            return None

    monkeypatch.setattr(
        "mono365.ui.credential_result.CredentialCreatedDialog",
        _StubCredentialDialog,
    )

    plan = ActionPlan(
        operation_id="op-tap",
        action_id=ACTION_CREATE_TAP,
        action_label="Create TAP",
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
        operation_id="op-tap",
        action_id=ACTION_CREATE_TAP,
        status=ActionStatus.SUCCEEDED,
        target_results=(),
        completed_at=NOW,
    )
    tap = EphemeralCredential(
        operation_id="op-tap",
        target_object_id=TARGET,
        target_upn="user@example.test",
        target_display_name="User",
        kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        secret_value=SECRET,
        expires_at=NOW,
    )
    outcome = ActionExecutionOutcome(
        plan=plan,
        execution=execution,
        ephemeral_credentials=(tap,),
    )
    window._action_execution_done(outcome)
    assert len(captured) == 1
    assert captured[0][0].secret_value == SECRET
    window._action_flow.clear_ephemeral_credentials.assert_called_once()
