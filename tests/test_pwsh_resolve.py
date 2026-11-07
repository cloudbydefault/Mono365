"""PowerShell 7 executable resolution for packaged GUI apps."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.worker import ExchangeWorkerClient
from mono365.exchange.models import ExchangeSessionStatus
from mono365.powershell.resolve import (
    pwsh_missing_message,
    resolve_pwsh_executable,
)


def test_resolve_prefers_path_which_result(tmp_path: Path) -> None:
    exe = tmp_path / "pwsh"
    exe.write_text("#!/bin/sh\ntrue\n")
    exe.chmod(0o755)
    with patch("mono365.powershell.resolve.shutil.which", return_value=str(exe)):
        assert resolve_pwsh_executable() == str(exe.resolve())


def test_macos_homebrew_path_without_gui_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    homebrew = Path("/opt/homebrew/bin/pwsh")

    def fake_is_file(self: Path) -> bool:
        return self == homebrew

    def fake_access(path: os.PathLike[str] | str, mode: int) -> bool:
        return Path(path) == homebrew and mode == os.X_OK

    with (
        patch("mono365.powershell.resolve.shutil.which", return_value=None),
        patch("mono365.powershell.resolve.platform.system", return_value="Darwin"),
        patch.object(Path, "is_file", fake_is_file),
        patch("mono365.powershell.resolve.os.access", fake_access),
    ):
        assert resolve_pwsh_executable() == str(homebrew.resolve())


def test_windows_program_files_installation(tmp_path: Path) -> None:
    root = tmp_path / "Program Files" / "PowerShell" / "7"
    root.mkdir(parents=True)
    exe = root / "pwsh.exe"
    exe.write_bytes(b"")
    exe.chmod(0o755)

    with (
        patch("mono365.powershell.resolve.shutil.which", return_value=None),
        patch("mono365.powershell.resolve.platform.system", return_value="Windows"),
        patch.dict(os.environ, {"ProgramFiles": str(tmp_path / "Program Files")}, clear=False),
        patch(
            "mono365.powershell.resolve._windows_candidates",
            return_value=(exe,),
        ),
    ):
        assert resolve_pwsh_executable() == str(exe.resolve())


def test_resolve_returns_none_when_absent() -> None:
    with (
        patch("mono365.powershell.resolve.shutil.which", return_value=None),
        patch("mono365.powershell.resolve._extra_candidates", return_value=()),
    ):
        assert resolve_pwsh_executable() is None


def test_pwsh_missing_message_includes_install_hint() -> None:
    text = pwsh_missing_message()
    assert "PowerShell 7 is required" in text
    assert "https://aka.ms/powershell" in text


def test_session_probe_and_worker_use_same_resolved_executable(
    tmp_path: Path,
) -> None:
    from mono365.core.resources import exchange_worker_script

    exe = tmp_path / "pwsh"
    exe.write_text("#!/bin/sh\necho ok\n")
    exe.chmod(0o755)
    resolved = str(exe.resolve())

    client = ExchangeWorkerClient(worker_script=exchange_worker_script())
    popen_calls: list[list[str]] = []

    process = MagicMock()
    process.poll.return_value = None
    process.stdout = MagicMock()
    process.stdout.readline.return_value = ""

    def fake_popen(command: list[str], **kwargs: object) -> MagicMock:
        popen_calls.append(command)
        return process

    probe_response = MagicMock(
        ok=True,
        result={
            "powershell_available": True,
            "module_installed": True,
            "module_version": "3.4.0",
            "powershell_path": resolved,
        },
    )

    with (
        patch(
            "mono365.exchange.session.resolve_pwsh_executable",
            return_value=resolved,
        ),
        patch("mono365.exchange.worker.resolve_pwsh_executable", return_value=resolved),
        patch("mono365.exchange.worker.subprocess.Popen", side_effect=fake_popen),
        patch.object(client, "request", return_value=probe_response),
        patch("mono365.exchange.worker.threading.Thread.start"),
    ):
        service = ExchangeSessionService(worker=client)
        service.refresh_environment_probe()
        client.shutdown(wait_s=0)

    assert client.powershell_executable == resolved
    assert len(popen_calls) == 1
    assert popen_calls[0][0] == resolved


def test_refresh_environment_reports_missing_powershell() -> None:
    worker = ExchangeWorkerClient()
    with patch("mono365.exchange.session.resolve_pwsh_executable", return_value=None):
        service = ExchangeSessionService(worker=worker)
        probe = service.refresh_environment_probe()
    assert probe.powershell_available is False
    assert service.state.status is ExchangeSessionStatus.POWERSHELL_MISSING
    assert "aka.ms/powershell" in (service.state.last_error or "")
