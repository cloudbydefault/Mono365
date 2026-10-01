"""Exchange delegate search worker error handling."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import ExchangeWorkerResponse
from mono365.exchange.shared_mailbox_permissions import search_delegate_recipients

_WORKER = Path("mono365/exchange/worker.ps1")
ALEX_UPN = "alex.wilber@contoso.com"
ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _case_body(source: str, operation: str) -> str:
    needle = f'"{operation}" {{'
    start = source.index(needle) + len(needle)
    depth = 1
    index = start
    while index < len(source) and depth:
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
        index += 1
    return source[start : index - 1]


def _extract_not_found_helper(source: str) -> str:
    match = re.search(
        r"(function Test-IsRecipientNotFoundError \{.*?\n\})\n\nfunction Invoke-AllowedOperation",
        source,
        re.DOTALL,
    )
    assert match is not None
    return match.group(1)


def test_worker_exact_lookup_uses_not_found_classifier() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    body = _case_body(source, "search_delegate_recipients")
    assert "Test-IsRecipientNotFoundError -ErrorRecord $_" in body
    assert "throw" in body.split("catch {", 1)[1]
    assert "-Identity $query" in body
    assert "-Anr $query" in body
    assert "-Filter" not in body
    assert "Invoke-Expression" not in source
    assert "UserPrincipalName" not in body


def test_exact_user_mailbox_found() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        True,
        result={
            "recipients": [
                {
                    "exchange_identity": "Alex Wilber",
                    "display_name": "Alex Wilber",
                    "primary_smtp_address": "AlexW@contoso.com",
                    "user_principal_name": ALEX_UPN,
                    "external_directory_object_id": ALEX_ID,
                    "recipient_type_details": "UserMailbox",
                }
            ]
        },
    )
    results = search_delegate_recipients(worker, ALEX_UPN)
    assert len(results) == 1
    assert results[0].external_directory_object_id == ALEX_ID


def test_exact_genuine_not_found_returns_empty() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r", True, result={"recipients": []}
    )
    assert search_delegate_recipients(worker, "missing.user@contoso.com") == ()


def test_exact_rbac_failure_raises_exchange_error() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        False,
        error_code="operation_failed",
        error_message="The user does not have sufficient permissions.",
    )
    with pytest.raises(ExchangeError, match="permissions"):
        search_delegate_recipients(worker, ALEX_UPN)


def test_exact_session_failure_raises_exchange_error() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        False,
        error_code="operation_failed",
        error_message="Exchange Online is not connected.",
    )
    with pytest.raises(ExchangeError, match="not connected"):
        search_delegate_recipients(worker, ALEX_UPN)


def test_exact_unexpected_failure_raises_exchange_error() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        False,
        error_code="operation_failed",
        error_message="An unexpected internal error occurred.",
    )
    with pytest.raises(ExchangeError):
        search_delegate_recipients(worker, ALEX_UPN)


def test_anr_failure_raises_exchange_error() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        False,
        error_code="operation_failed",
        error_message="Service unavailable.",
    )
    with pytest.raises(ExchangeError, match="Service unavailable"):
        search_delegate_recipients(worker, "alex w")


def test_exact_shared_mailbox_lookup_filtered_to_empty() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r", True, result={"recipients": []}
    )
    assert search_delegate_recipients(worker, "smb@contoso.com") == ()


def test_not_found_helper_uses_structured_metadata() -> None:
    helper = _extract_not_found_helper(_WORKER.read_text(encoding="utf-8"))
    assert "FullyQualifiedErrorId" in helper
    assert "ManagementObjectNotFound" in helper
    assert "InnerException" in helper
    assert "CategoryInfo.Reason" in helper


def _run_pwsh_helper_script(script: str) -> None:
    if shutil.which("pwsh") is None:
        pytest.skip("pwsh not available")
    completed = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
    )
    if completed.returncode == -6:
        pytest.skip("pwsh unavailable in this environment")
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)


def test_not_found_helper_classifies_management_object_not_found() -> None:
    helper = _extract_not_found_helper(_WORKER.read_text(encoding="utf-8"))
    script = f"""
$ErrorActionPreference = "Stop"
{helper}
$record = [System.Management.Automation.ErrorRecord]::new(
    (New-Object System.Exception "missing"),
    "0,Microsoft.Exchange.Management.Tasks.ManagementObjectNotFoundException",
    [System.Management.Automation.ErrorCategory]::InvalidOperation,
    $null
)
if (-not (Test-IsRecipientNotFoundError -ErrorRecord $record)) {{
    throw "expected not-found classification"
}}
"""
    _run_pwsh_helper_script(script)


def test_not_found_helper_rejects_rbac_error() -> None:
    helper = _extract_not_found_helper(_WORKER.read_text(encoding="utf-8"))
    script = f"""
$ErrorActionPreference = "Stop"
{helper}
$record = [System.Management.Automation.ErrorRecord]::new(
    (New-Object System.UnauthorizedAccessException "denied"),
    "UnauthorizedAccessException",
    [System.Management.Automation.ErrorCategory]::PermissionDenied,
    $null
)
if (Test-IsRecipientNotFoundError -ErrorRecord $record) {{
    throw "RBAC error must not be classified as not-found"
}}
"""
    _run_pwsh_helper_script(script)
