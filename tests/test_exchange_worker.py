"""Exchange worker IPC, timeout, and protocol tests."""

from __future__ import annotations

import json
import queue
from unittest.mock import MagicMock, patch

import pytest

from mono365.exchange.errors import ExchangeProtocolError
from mono365.exchange.safe_errors import sanitize_exchange_error
from mono365.exchange.worker import (
    ExchangeWorkerClient,
    _parse_response,
    _SHUTDOWN_WAIT_S,
)
from mono365.exchange.worker_ops import classify_worker_operation


def test_classify_mutation_vs_read() -> None:
    assert classify_worker_operation("get_distribution_group").value == "read"
    assert (
        classify_worker_operation("remove_distribution_group_member").value
        == "mutation"
    )
    assert (
        classify_worker_operation("add_distribution_group_member").value
        == "mutation"
    )
    assert classify_worker_operation("list_shared_mailboxes").value == "read"
    assert classify_worker_operation("search_delegate_recipients").value == "read"
    assert (
        classify_worker_operation("grant_mailbox_full_access").value == "mutation"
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
    client = ExchangeWorkerClient(sleep=lambda _s: None)
    client._process = MagicMock()
    client._process.stdin = MagicMock()

    def poll() -> int | None:
        return 0 if client._reader_stop.is_set() else None

    client._process.poll.side_effect = poll
    with pytest.raises(ExchangeProtocolError) as exc:
        client._read_response(
            "missing",
            timeout_s=0.05,
            operation_kind=classify_worker_operation("remove_distribution_group_member"),
            dispatched=True,
        )
    assert exc.value.ambiguity is True


def test_timeout_invalidates_worker() -> None:
    client = ExchangeWorkerClient(sleep=lambda _s: None)
    client._process = MagicMock()
    client._process.stdin = MagicMock()

    def poll() -> int | None:
        return 0 if client._reader_stop.is_set() else None

    client._process.poll.side_effect = poll
    with pytest.raises(ExchangeProtocolError, match="timed out"):
        client._read_response(
            "missing",
            timeout_s=0.05,
            operation_kind=classify_worker_operation("probe_environment"),
            dispatched=False,
        )
    assert client._process is None


class _Clock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _client_with_clock() -> tuple[ExchangeWorkerClient, _Clock]:
    clock = _Clock()
    client = ExchangeWorkerClient(sleep=clock.sleep)
    client._monotonic = clock.monotonic

    def wait(timeout: float) -> object:
        clock.now += timeout
        raise queue.Empty

    client._wait_for_queue = wait  # type: ignore[method-assign]
    return client, clock


def _hanging_process() -> MagicMock:
    process = MagicMock()
    process.poll.return_value = None
    process.stdin = MagicMock()
    process.kill = MagicMock()
    return process


def test_shutdown_bounded_healthy_disconnect() -> None:
    clock = _Clock()
    client = ExchangeWorkerClient(sleep=clock.sleep)
    client._monotonic = clock.monotonic
    process = MagicMock()
    process.stdin = MagicMock()

    def close_stdin() -> None:
        process.poll.return_value = 0

    process.poll.return_value = None
    process.stdin.close.side_effect = close_stdin
    client._process = process

    def wait(_timeout: float) -> object:
        from mono365.exchange.worker import _QueuedProtocolLine

        raw = json.dumps({"request_id": "req-1", "ok": True, "result": {}})
        return _QueuedProtocolLine("req-1", raw)

    client._wait_for_queue = wait  # type: ignore[method-assign]
    with patch("mono365.exchange.worker.uuid.uuid4", return_value="req-1"):
        client.shutdown_bounded(wait_s=2.0)
    assert client._process is None
    process.kill.assert_not_called()
    assert clock.now - 1_000.0 <= 2.0


def test_shutdown_bounded_when_worker_ignores_disconnect() -> None:
    client, clock = _client_with_clock()
    process = _hanging_process()
    client._process = process
    client.shutdown_bounded(wait_s=2.0)
    assert client._process is None
    process.kill.assert_called()
    assert clock.now - 1_000.0 <= 2.0 + 1e-9


def test_shutdown_bounded_kills_process_that_does_not_exit() -> None:
    client, clock = _client_with_clock()
    process = _hanging_process()
    client._process = process
    client.shutdown_bounded(wait_s=1.5)
    process.kill.assert_called()
    assert client._process is None
    assert clock.now - 1_000.0 <= 1.5 + 1e-9


def test_shutdown_bounded_does_not_add_default_invalidate_budget() -> None:
    client, clock = _client_with_clock()
    process = _hanging_process()
    client._process = process
    client.shutdown_bounded(wait_s=2.0)
    elapsed = clock.now - 1_000.0
    assert elapsed <= 2.0 + 1e-9
    assert elapsed < _SHUTDOWN_WAIT_S
    assert client._process is None
    process.kill.assert_called()


def test_normal_timeout_still_uses_default_invalidate_wait() -> None:
    clock = _Clock()
    client = ExchangeWorkerClient(sleep=clock.sleep)
    client._monotonic = clock.monotonic
    process = _hanging_process()
    client._process = process

    def wait(timeout: float) -> object:
        clock.now += timeout
        raise queue.Empty

    client._wait_for_queue = wait  # type: ignore[method-assign]
    with pytest.raises(ExchangeProtocolError, match="timed out"):
        client._read_response(
            "missing",
            timeout_s=0.2,
            operation_kind=classify_worker_operation("probe_environment"),
            dispatched=False,
        )
    assert clock.now - 1_000.0 >= _SHUTDOWN_WAIT_S
    process.kill.assert_called()
    assert client._process is None


def test_worker_ps1_has_no_invoke_expression() -> None:
    from pathlib import Path

    text = Path("mono365/exchange/worker.ps1").read_text(encoding="utf-8")
    assert "Invoke-Expression" not in text
    assert "iex" not in text.casefold()


def test_add_distribution_group_member_uses_exact_worker_operation() -> None:
    from mono365.exchange.models import ExchangeWorkerResponse
    from mono365.exchange.mutation import add_distribution_group_member

    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        request_id="1",
        ok=True,
        result={"added": True},
    )
    add_distribution_group_member(
        worker,
        group_identity="g@contoso.com",
        member_identity="user@contoso.com",
    )
    worker.request.assert_called_once()
    assert worker.request.call_args[0][0] == "add_distribution_group_member"
    assert worker.request.call_args[0][1] == {
        "group_identity": "g@contoso.com",
        "member_identity": "user@contoso.com",
    }


def test_add_distribution_group_member_ambiguity_raises() -> None:
    from mono365.exchange.errors import ExchangeError
    from mono365.exchange.models import ExchangeWorkerResponse
    from mono365.exchange.mutation import add_distribution_group_member

    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        request_id="1",
        ok=False,
        error_message="timeout",
        ambiguity=True,
    )
    with pytest.raises(ExchangeError) as exc:
        add_distribution_group_member(worker, group_identity="g", member_identity="u")
    assert exc.value.ambiguity is True
    assert worker.request.call_count == 1


def test_add_distribution_group_member_rbac_raises_permission_error() -> None:
    from mono365.exchange.errors import ExchangePermissionError
    from mono365.exchange.models import ExchangeWorkerResponse
    from mono365.exchange.mutation import add_distribution_group_member

    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        request_id="1",
        ok=False,
        error_message="AccessDenied",
        ambiguity=False,
    )
    with pytest.raises(ExchangePermissionError):
        add_distribution_group_member(worker, group_identity="g", member_identity="u")
    assert worker.request.call_count == 1


def test_add_distribution_group_member_deterministic_failure() -> None:
    from mono365.exchange.errors import ExchangeError
    from mono365.exchange.models import ExchangeWorkerResponse
    from mono365.exchange.mutation import add_distribution_group_member

    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        request_id="1",
        ok=False,
        error_message="Cmdlet failed",
        ambiguity=False,
    )
    with pytest.raises(ExchangeError) as exc:
        add_distribution_group_member(worker, group_identity="g", member_identity="u")
    assert exc.value.ambiguity is False
    assert worker.request.call_count == 1


def test_worker_ps1_invoke_allowed_operation_uses_arguments_not_args() -> None:
    from pathlib import Path
    import re

    text = Path("mono365/exchange/worker.ps1").read_text(encoding="utf-8")
    match = re.search(
        r"function Invoke-AllowedOperation\s*\{([^}]+)\}",
        text,
        re.DOTALL,
    )
    assert match is not None
    header = match.group(1)
    assert "[hashtable]$Arguments" in header
    assert "[hashtable]$Args" not in header
    assert "$Arguments[" in text
    assert "$Args[" not in text
    assert "-Arguments $argsTable" in text
    assert "-Args $argsTable" not in text
