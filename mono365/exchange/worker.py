"""Persistent PowerShell 7 Exchange worker IPC."""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mono365.core.resources import exchange_worker_script
from mono365.exchange.errors import ExchangeProtocolError, ExchangeSessionError
from mono365.powershell.resolve import pwsh_missing_message, resolve_pwsh_executable
from mono365.exchange.models import ExchangeWorkerResponse
from mono365.exchange.safe_errors import sanitize_exchange_error
from mono365.exchange.worker_ops import (
    ExchangeWorkerOperationKind,
    classify_worker_operation,
    is_known_worker_operation,
)

_PROTOCOL_PREFIX = "MONO365_JSON:"
_DEFAULT_READ_TIMEOUT_S = 120.0
_DEFAULT_MUTATION_TIMEOUT_S = 180.0
_DEFAULT_CONNECT_TIMEOUT_S = 600.0
_SHUTDOWN_WAIT_S = 3.0


@dataclass(frozen=True, slots=True)
class _QueuedProtocolLine:
    request_id: str
    payload: str


@dataclass(frozen=True, slots=True)
class _WorkerExited:
    pass


class ExchangeWorkerClient:
    """Single serialized client for the Exchange worker process."""

    def __init__(
        self,
        *,
        powershell_executable: str | None = None,
        worker_script: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._powershell = powershell_executable
        self._worker_script = worker_script or exchange_worker_script()
        self._sleep = sleep
        self._monotonic = time.monotonic
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._logger = logging.getLogger(__name__)
        self._line_queue: queue.Queue[_QueuedProtocolLine | _WorkerExited] = (
            queue.Queue()
        )
        self._reader_thread: threading.Thread | None = None
        self._reader_stop = threading.Event()
        self._instance_id = 0

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def instance_id(self) -> int:
        return self._instance_id

    @property
    def powershell_executable(self) -> str | None:
        return self._powershell

    def bind_powershell_executable(self, path: str) -> None:
        if self.is_running:
            return
        self._powershell = path

    def _resolve_powershell_command(self) -> str:
        if self._powershell is not None:
            return self._powershell
        resolved = resolve_pwsh_executable()
        if resolved is None:
            raise ExchangeSessionError(
                pwsh_missing_message(),
                code="powershell_missing",
            )
        self._powershell = resolved
        return resolved

    def start(self) -> None:
        if self.is_running:
            return
        if not self._worker_script.is_file():
            raise ExchangeSessionError(
                "Exchange worker script is missing.",
                code="worker_missing",
            )
        pwsh_command = self._resolve_powershell_command()
        self._reader_stop.clear()
        self._drain_queue()
        self._process = subprocess.Popen(
            [
                pwsh_command,
                "-NoLogo",
                "-NoProfile",
                "-File",
                str(self._worker_script),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        self._instance_id += 1
        self._reader_thread = threading.Thread(
            target=self._stdout_reader_loop,
            name="exchange-worker-stdout",
            daemon=True,
        )
        self._reader_thread.start()

    def shutdown(self, *, wait_s: float = _SHUTDOWN_WAIT_S) -> None:
        self._invalidate_worker(wait_s=wait_s)

    def shutdown_bounded(self, *, wait_s: float) -> None:
        """Best-effort disconnect + terminate within a single overall budget."""
        deadline = self._monotonic() + max(0.0, wait_s)
        remaining = max(0.0, deadline - self._monotonic())
        acquired = self._lock.acquire(timeout=remaining)
        try:
            if acquired and self.is_running:
                remaining = max(0.0, deadline - self._monotonic())
                if remaining > 0:
                    try:
                        self._request_locked(
                            "disconnect_exchange",
                            {},
                            timeout_s=remaining,
                            kind=classify_worker_operation("disconnect_exchange"),
                            deadline=deadline,
                        )
                    except Exception:
                        pass
            remaining = max(0.0, deadline - self._monotonic())
            self._invalidate_worker(wait_s=remaining, deadline=deadline)
        finally:
            if acquired:
                self._lock.release()

    def request(
        self,
        operation: str,
        arguments: dict[str, object] | None = None,
        *,
        timeout_s: float = _DEFAULT_READ_TIMEOUT_S,
        deadline: float | None = None,
    ) -> ExchangeWorkerResponse:
        if not is_known_worker_operation(operation):
            raise ExchangeProtocolError(
                f"Unknown Exchange worker operation: {operation}",
                code="unknown_operation",
            )
        kind = classify_worker_operation(operation)
        with self._lock:
            if not self.is_running:
                self.start()
            return self._request_locked(
                operation,
                arguments or {},
                timeout_s=timeout_s,
                kind=kind,
                deadline=deadline,
            )

    def _request_locked(
        self,
        operation: str,
        arguments: dict[str, object],
        *,
        timeout_s: float,
        kind: ExchangeWorkerOperationKind,
        deadline: float | None = None,
    ) -> ExchangeWorkerResponse:
        process = self._process
        if process is None or process.stdin is None:
            raise ExchangeSessionError("Exchange worker is not running.", code="worker_stopped")
        request_id = str(uuid.uuid4())
        payload = {
            "request_id": request_id,
            "operation": operation,
            "arguments": arguments,
        }
        line = json.dumps(payload, separators=(",", ":"))
        dispatched = False
        try:
            process.stdin.write(line + "\n")
            process.stdin.flush()
            dispatched = True
        except OSError as error:
            ambiguity = kind is ExchangeWorkerOperationKind.MUTATION
            self._invalidate_worker(deadline=deadline)
            raise ExchangeSessionError(
                "Exchange worker IPC write failed.",
                code="ipc_write_failed",
                ambiguity=ambiguity,
            ) from error
        try:
            return self._read_response(
                request_id,
                timeout_s=timeout_s,
                operation_kind=kind,
                dispatched=dispatched,
                deadline=deadline,
            )
        except ExchangeProtocolError as error:
            if operation == "connect_exchange" or kind is ExchangeWorkerOperationKind.READ:
                self._invalidate_worker(deadline=deadline)
            elif kind is ExchangeWorkerOperationKind.MUTATION and dispatched:
                self._invalidate_worker(deadline=deadline)
                if not error.ambiguity:
                    raise ExchangeProtocolError(
                        error.message,
                        code=error.code,
                        ambiguity=True,
                    ) from error
            raise
        except ExchangeSessionError as error:
            if operation == "connect_exchange" or kind is ExchangeWorkerOperationKind.READ:
                self._invalidate_worker(deadline=deadline)
            elif kind is ExchangeWorkerOperationKind.MUTATION and dispatched:
                self._invalidate_worker(deadline=deadline)
                if not error.ambiguity:
                    raise ExchangeSessionError(
                        error.message,
                        code=error.code,
                        ambiguity=True,
                    ) from error
            raise

    def _read_response(
        self,
        request_id: str,
        *,
        timeout_s: float,
        operation_kind: ExchangeWorkerOperationKind,
        dispatched: bool,
        deadline: float | None = None,
    ) -> ExchangeWorkerResponse:
        timeout_deadline = self._monotonic() + timeout_s
        effective_deadline = (
            timeout_deadline if deadline is None else min(timeout_deadline, deadline)
        )
        while True:
            remaining = effective_deadline - self._monotonic()
            if remaining <= 0:
                ambiguity = (
                    operation_kind is ExchangeWorkerOperationKind.MUTATION and dispatched
                )
                self._invalidate_worker(deadline=deadline)
                raise ExchangeProtocolError(
                    "Exchange worker response timed out.",
                    code="timeout",
                    ambiguity=ambiguity,
                )
            if self._process is not None and self._process.poll() is not None:
                ambiguity = (
                    operation_kind is ExchangeWorkerOperationKind.MUTATION and dispatched
                )
                self._invalidate_worker(deadline=deadline)
                raise ExchangeSessionError(
                    "Exchange worker exited unexpectedly.",
                    code="worker_exited",
                    ambiguity=ambiguity,
                )
            try:
                item = self._wait_for_queue(min(remaining, 0.25))
            except queue.Empty:
                continue
            if isinstance(item, _WorkerExited):
                ambiguity = (
                    operation_kind is ExchangeWorkerOperationKind.MUTATION and dispatched
                )
                self._invalidate_worker(deadline=deadline)
                raise ExchangeSessionError(
                    "Exchange worker exited unexpectedly.",
                    code="worker_exited",
                    ambiguity=ambiguity,
                )
            if item.request_id != request_id:
                continue
            return _parse_response(item.payload, request_id)

    def _wait_for_queue(self, timeout: float) -> _QueuedProtocolLine | _WorkerExited:
        return self._line_queue.get(timeout=timeout)

    def _stdout_reader_loop(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            return
        while not self._reader_stop.is_set():
            line = process.stdout.readline()
            if not line:
                if process.poll() is not None:
                    self._line_queue.put(_WorkerExited())
                break
            line = line.rstrip("\r\n")
            if not line.startswith(_PROTOCOL_PREFIX):
                self._logger.debug("Exchange worker emitted non-protocol output.")
                continue
            raw = line[len(_PROTOCOL_PREFIX) :]
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            response_id = str(data.get("request_id", ""))
            if not response_id:
                continue
            self._line_queue.put(_QueuedProtocolLine(response_id, raw))

    def _invalidate_worker(
        self,
        *,
        wait_s: float | None = None,
        deadline: float | None = None,
    ) -> None:
        if deadline is not None:
            wait_s = max(0.0, deadline - self._monotonic())
        elif wait_s is None:
            wait_s = _SHUTDOWN_WAIT_S
        self._reader_stop.set()
        process = self._process
        self._process = None
        if process is not None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except OSError:
                pass
            stop_at = self._monotonic() + wait_s
            while self._monotonic() < stop_at:
                if process.poll() is not None:
                    break
                self._sleep(min(0.05, max(0.0, stop_at - self._monotonic())))
            if process.poll() is None:
                process.kill()
        self._drain_queue()
        reader = self._reader_thread
        if reader is not None and reader.is_alive():
            join_s = (
                0.5 if deadline is None else max(0.0, deadline - self._monotonic())
            )
            reader.join(timeout=join_s)
        self._reader_thread = None

    def _drain_queue(self) -> None:
        while True:
            try:
                self._line_queue.get_nowait()
            except queue.Empty:
                break


def _parse_response(raw: str, expected_request_id: str) -> ExchangeWorkerResponse:
    try:
        data: dict[str, Any] = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ExchangeProtocolError(
            "Exchange worker returned invalid JSON.",
            code="protocol_error",
        ) from error
    response_id = str(data.get("request_id", ""))
    if response_id != expected_request_id:
        raise ExchangeProtocolError(
            "Exchange worker response correlation failed.",
            code="protocol_error",
        )
    ok = bool(data.get("ok"))
    if ok:
        result = data.get("result")
        if not isinstance(result, dict):
            result = {}
        return ExchangeWorkerResponse(
            request_id=response_id,
            ok=True,
            result=result,
        )
    return ExchangeWorkerResponse(
        request_id=response_id,
        ok=False,
        error_code=str(data.get("error_code") or "operation_failed"),
        error_message=sanitize_exchange_error(
            str(data.get("error_message") or "Exchange operation failed.")
        ),
        ambiguity=bool(data.get("ambiguity")),
    )


def connect_timeout_s() -> float:
    return _DEFAULT_CONNECT_TIMEOUT_S


def mutation_timeout_s() -> float:
    return _DEFAULT_MUTATION_TIMEOUT_S
