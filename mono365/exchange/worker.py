"""Persistent PowerShell 7 Exchange worker IPC."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mono365.exchange.errors import ExchangeProtocolError, ExchangeSessionError
from mono365.exchange.models import ExchangeWorkerResponse

_PROTOCOL_PREFIX = "MONO365_JSON:"
_DEFAULT_STARTUP_TIMEOUT_S = 30.0
_DEFAULT_READ_TIMEOUT_S = 120.0
_DEFAULT_MUTATION_TIMEOUT_S = 180.0
_DEFAULT_CONNECT_TIMEOUT_S = 600.0


class ExchangeWorkerClient:
    """Single serialized client for the Exchange worker process."""

    def __init__(
        self,
        *,
        powershell_executable: str = "pwsh",
        worker_script: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._powershell = powershell_executable
        self._worker_script = worker_script or Path(__file__).with_name("worker.ps1")
        self._sleep = sleep
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._logger = logging.getLogger(__name__)

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        if self.is_running:
            return
        if not self._worker_script.is_file():
            raise ExchangeSessionError(
                "Exchange worker script is missing.",
                code="worker_missing",
            )
        self._process = subprocess.Popen(
            [
                self._powershell,
                "-NoLogo",
                "-NoProfile",
                "-File",
                str(self._worker_script),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def shutdown(self, *, wait_s: float = 5.0) -> None:
        process = self._process
        if process is None:
            return
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            self._sleep(0.1)
        if process.poll() is None:
            process.kill()
        self._process = None

    def request(
        self,
        operation: str,
        arguments: dict[str, object] | None = None,
        *,
        timeout_s: float = _DEFAULT_READ_TIMEOUT_S,
    ) -> ExchangeWorkerResponse:
        with self._lock:
            if not self.is_running:
                self.start()
            return self._request_locked(operation, arguments or {}, timeout_s=timeout_s)

    def _request_locked(
        self,
        operation: str,
        arguments: dict[str, object],
        *,
        timeout_s: float,
    ) -> ExchangeWorkerResponse:
        process = self._process
        if process is None or process.stdin is None or process.stdout is None:
            raise ExchangeSessionError("Exchange worker is not running.", code="worker_stopped")
        request_id = str(uuid.uuid4())
        payload = {
            "request_id": request_id,
            "operation": operation,
            "arguments": arguments,
        }
        line = json.dumps(payload, separators=(",", ":"))
        try:
            process.stdin.write(line + "\n")
            process.stdin.flush()
        except OSError as error:
            raise ExchangeSessionError(
                "Exchange worker IPC write failed.",
                code="ipc_write_failed",
                ambiguity=True,
            ) from error
        response = self._read_response(process, request_id, timeout_s=timeout_s)
        return response

    def _read_response(
        self,
        process: subprocess.Popen[str],
        request_id: str,
        *,
        timeout_s: float,
    ) -> ExchangeWorkerResponse:
        assert process.stdout is not None
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise ExchangeSessionError(
                    "Exchange worker exited unexpectedly.",
                    code="worker_exited",
                    ambiguity=True,
                )
            line = process.stdout.readline()
            if not line:
                self._sleep(0.05)
                continue
            line = line.rstrip("\r\n")
            if not line.startswith(_PROTOCOL_PREFIX):
                self._logger.debug("Exchange worker noise: %s", line[:200])
                continue
            return _parse_response(line[len(_PROTOCOL_PREFIX) :], request_id)
        raise ExchangeProtocolError(
            "Exchange worker response timed out.",
            code="timeout",
            ambiguity=True,
        )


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
        error_message=str(data.get("error_message") or "Exchange operation failed."),
        ambiguity=bool(data.get("ambiguity")),
    )


def connect_timeout_s() -> float:
    return _DEFAULT_CONNECT_TIMEOUT_S


def mutation_timeout_s() -> float:
    return _DEFAULT_MUTATION_TIMEOUT_S
