"""Exchange worker IPC, timeout, and protocol tests."""

from __future__ import annotations

import json
import queue
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from mono365.exchange.errors import ExchangeProtocolError, ExchangeSessionError
from mono365.exchange.safe_errors import sanitize_exchange_error
from mono365.exchange.worker import ExchangeWorkerClient, _parse_response
from mono365.exchange.worker_ops import classify_worker_operation


def test_classify_mutation_vs_read() -> None:
    assert classify_worker_operation("get_distribution_group").value == "read"
    assert (
        classify_worker_operation("remove_distribution_group_member").value
        == "mutation"
    )


def test_unknown_operation_rejected() -> None:
    client = ExchangeWorkerClient()
    with pytest.raises(ExchangeProtocolError, match="Unknown"):
        client.request("invoke_arbitrary_script")


def test_parse_response_correlation() -> None:
    raw = json.dumps({"request_id": "abc", "ok": True, "result": {"x": 1}})
    response = _parse_response(raw, "abc")
    assert response.ok
    assert response.result == {"x": 1}


def test_parse_response_wrong_request_id() -> None:
    raw = json.dumps({"request_id": "other", "ok": True, "result": {}})
    with pytest.raises(ExchangeProtocolError):
        _parse_response(raw, "abc")


def test_sanitize_strips_bearer() -> None:
    text = sanitize_exchange_error("Failed Bearer abc.def.ghi token")
    assert "abc.def" not in text
    assert "redacted" in text


def test_late_response_not_consumed_by_next_request() -> None:
    from mono365.exchange.worker import _QueuedProtocolLine

    client = ExchangeWorkerClient()
    client._line_queue.put(
        _QueuedProtocolLine(
            "late",
            json.dumps({"request_id": "late", "ok": True, "result": {}}),
        )
    )
    client._line_queue.put(
        _QueuedProtocolLine(
            "current",
            json.dumps({"request_id": "current", "ok": True, "result": {"v": 1}}),
        )
    )
    client._process = MagicMock()
    client._process.poll.return_value = None
    response = client._read_response(
        "current",
        timeout_s=1.0,
        operation_kind=classify_worker_operation("probe_environment"),
        dispatched=True,
    )
    assert response.result == {"v": 1}


def test_mutation_timeout_sets_ambiguity() -> None:
    client = ExchangeWorkerClient()
    client._process = MagicMock()
    client._process.poll.return_value = None
    with pytest.raises(ExchangeProtocolError) as exc:
        client._read_response(
            "missing",
            timeout_s=0.05,
            operation_kind=classify_worker_operation("remove_distribution_group_member"),
            dispatched=True,
        )
    assert exc.value.ambiguity is True


def test_timeout_invalidates_worker() -> None:
    client = ExchangeWorkerClient()
    client._process = MagicMock()
    client._process.poll.return_value = None
    client._process.stdin = MagicMock()
    with pytest.raises(ExchangeProtocolError, match="timed out"):
        client._read_response(
            "missing",
            timeout_s=0.05,
            operation_kind=classify_worker_operation("probe_environment"),
            dispatched=False,
        )
    assert client._process is None


def test_worker_ps1_has_no_invoke_expression() -> None:
    from pathlib import Path

    text = Path("mono365/exchange/worker.ps1").read_text(encoding="utf-8")
    assert "Invoke-Expression" not in text
    assert "iex" not in text.casefold()
