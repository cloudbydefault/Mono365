"""Exchange discovery / environment probe tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from mono365.exchange.discovery import probe_environment
from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import ExchangeSessionStatus
from mono365.exchange.session import ExchangeSessionService


def test_probe_environment_raises_on_worker_failure() -> None:
    worker = MagicMock()
    worker.request.return_value = MagicMock(
        ok=False,
        result=None,
        error_code="operation_failed",
        error_message="probe failed",
    )
    with pytest.raises(ExchangeError, match="probe failed") as exc:
        probe_environment(worker)
    assert exc.value.code == "operation_failed"


def test_refresh_probe_worker_failure_sets_broken_not_missing() -> None:
    worker = MagicMock()
    worker.is_running = True
    service = ExchangeSessionService(worker=worker)
    worker.request.return_value = MagicMock(
        ok=False,
        result=None,
        error_code="operation_failed",
        error_message="Cannot convert value",
    )
    with patch(
        "mono365.exchange.session.resolve_pwsh_executable",
        return_value="/usr/local/bin/pwsh",
    ):
        probe = service.refresh_environment_probe()
    assert probe.powershell_available is True
    assert service.state.status is ExchangeSessionStatus.BROKEN
    assert service.state.last_error is not None
    assert service.state.status is not ExchangeSessionStatus.POWERSHELL_MISSING
    assert service.state.status is not ExchangeSessionStatus.MODULE_MISSING


def test_refresh_probe_module_missing_when_worker_reports_absent() -> None:
    worker = MagicMock()
    worker.is_running = True
    service = ExchangeSessionService(worker=worker)
    worker.request.return_value = MagicMock(
        ok=True,
        result={
            "powershell_available": True,
            "module_installed": False,
            "module_version": None,
            "powershell_path": "/usr/local/bin/pwsh",
        },
    )
    with patch(
        "mono365.exchange.session.resolve_pwsh_executable",
        return_value="/usr/local/bin/pwsh",
    ):
        service.refresh_environment_probe()
    assert service.state.status is ExchangeSessionStatus.MODULE_MISSING
