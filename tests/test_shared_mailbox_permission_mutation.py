"""Allow-listed shared mailbox permission mutation wrappers and worker.ps1."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mono365.exchange.errors import ExchangePermissionError
from mono365.exchange.models import ExchangeWorkerResponse
from mono365.exchange.permission_mutation import (
    grant_mailbox_full_access,
    grant_mailbox_send_on_behalf,
    grant_recipient_send_as,
    remove_mailbox_full_access,
    remove_mailbox_send_on_behalf,
    remove_recipient_send_as,
)
from mono365.exchange.worker import mutation_timeout_s
from mono365.exchange.worker_ops import is_known_worker_operation
from tests.shared_mailbox_delegation_fakes import denied

_WORKER = Path("mono365/exchange/worker.ps1")


def _ok_worker() -> MagicMock:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse("r", True, result={"ok": True})
    return worker


def test_grant_mailbox_full_access_exact_operation_and_args() -> None:
    worker = _ok_worker()
    grant_mailbox_full_access(
        worker,
        mailbox_identity="support",
        delegate_identity="alex@contoso.com",
        auto_mapping=False,
    )
    worker.request.assert_called_once_with(
        "grant_mailbox_full_access",
        {
            "mailbox_identity": "support",
            "delegate_identity": "alex@contoso.com",
            "auto_mapping": False,
        },
        timeout_s=mutation_timeout_s(),
    )


def test_remove_mailbox_full_access_exact_args() -> None:
    worker = _ok_worker()
    remove_mailbox_full_access(
        worker,
        mailbox_identity="support",
        delegate_identity="alex@contoso.com",
    )
    worker.request.assert_called_once_with(
        "remove_mailbox_full_access",
        {
            "mailbox_identity": "support",
            "delegate_identity": "alex@contoso.com",
        },
        timeout_s=mutation_timeout_s(),
    )


def test_grant_recipient_send_as_exact_args() -> None:
    worker = _ok_worker()
    grant_recipient_send_as(
        worker,
        mailbox_identity="support",
        delegate_identity="alex@contoso.com",
    )
    assert worker.request.call_args.args[0] == "grant_recipient_send_as"
    assert worker.request.call_args.args[1] == {
        "mailbox_identity": "support",
        "delegate_identity": "alex@contoso.com",
    }


def test_remove_recipient_send_as_exact_args() -> None:
    worker = _ok_worker()
    remove_recipient_send_as(
        worker,
        mailbox_identity="support",
        delegate_identity="alex@contoso.com",
    )
    assert worker.request.call_args.args[0] == "remove_recipient_send_as"


def test_grant_mailbox_send_on_behalf_exact_args() -> None:
    worker = _ok_worker()
    grant_mailbox_send_on_behalf(
        worker,
        mailbox_identity="support",
        delegate_identity="carol@contoso.com",
    )
    worker.request.assert_called_once_with(
        "grant_mailbox_send_on_behalf",
        {
            "mailbox_identity": "support",
            "delegate_identity": "carol@contoso.com",
        },
        timeout_s=mutation_timeout_s(),
    )


def test_remove_mailbox_send_on_behalf_exact_args() -> None:
    worker = _ok_worker()
    remove_mailbox_send_on_behalf(
        worker,
        mailbox_identity="support",
        delegate_identity="bob@contoso.com",
    )
    worker.request.assert_called_once_with(
        "remove_mailbox_send_on_behalf",
        {
            "mailbox_identity": "support",
            "delegate_identity": "bob@contoso.com",
        },
        timeout_s=mutation_timeout_s(),
    )


@pytest.mark.parametrize(
    "fn,kwargs",
    [
        (
            grant_mailbox_full_access,
            {
                "mailbox_identity": "support",
                "delegate_identity": "alex@contoso.com",
                "auto_mapping": True,
            },
        ),
        (
            remove_mailbox_full_access,
            {"mailbox_identity": "support", "delegate_identity": "alex@contoso.com"},
        ),
        (
            grant_recipient_send_as,
            {"mailbox_identity": "support", "delegate_identity": "alex@contoso.com"},
        ),
        (
            remove_recipient_send_as,
            {"mailbox_identity": "support", "delegate_identity": "alex@contoso.com"},
        ),
        (
            grant_mailbox_send_on_behalf,
            {"mailbox_identity": "support", "delegate_identity": "alex@contoso.com"},
        ),
        (
            remove_mailbox_send_on_behalf,
            {"mailbox_identity": "support", "delegate_identity": "alex@contoso.com"},
        ),
    ],
)
def test_rbac_becomes_permission_error(fn, kwargs) -> None:
    worker = MagicMock()
    worker.request.return_value = denied()
    with pytest.raises(ExchangePermissionError, match="did not permit"):
        fn(worker, **kwargs)
    assert worker.request.call_count == 1


def test_unknown_operation_not_allow_listed() -> None:
    assert is_known_worker_operation("invoke_arbitrary_script") is False
    assert is_known_worker_operation("grant_mailbox_send_on_behalf") is True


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


def test_worker_ps1_fixed_cmdlets_and_incremental_send_on_behalf() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    assert "Invoke-Expression" not in source
    assert "iex " not in source.casefold()

    full_grant = _case_body(source, "grant_mailbox_full_access")
    assert "Add-MailboxPermission" in full_grant
    assert "-AccessRights FullAccess" in full_grant

    full_remove = _case_body(source, "remove_mailbox_full_access")
    assert "Remove-MailboxPermission" in full_remove
    assert "-AccessRights FullAccess" in full_remove

    send_grant = _case_body(source, "grant_recipient_send_as")
    assert "Add-RecipientPermission" in send_grant
    assert "-AccessRights SendAs" in send_grant

    send_remove = _case_body(source, "remove_recipient_send_as")
    assert "Remove-RecipientPermission" in send_remove
    assert "-AccessRights SendAs" in send_remove

    behalf_grant = _case_body(source, "grant_mailbox_send_on_behalf")
    assert "GrantSendOnBehalfTo" in behalf_grant
    assert "@{Add=" in behalf_grant
    assert "Get-Mailbox" not in behalf_grant
    assert "$updated" not in behalf_grant
    assert "$current" not in behalf_grant

    behalf_remove = _case_body(source, "remove_mailbox_send_on_behalf")
    assert "GrantSendOnBehalfTo" in behalf_remove
    assert "@{Remove=" in behalf_remove
    assert "Get-Mailbox" not in behalf_remove
    assert "$updated" not in behalf_remove
    assert "$current" not in behalf_remove


@pytest.mark.parametrize(
    ("operation", "cmdlet"),
    (
        ("grant_mailbox_full_access", "Add-MailboxPermission"),
        ("remove_mailbox_full_access", "Remove-MailboxPermission"),
        ("grant_recipient_send_as", "Add-RecipientPermission"),
        ("remove_recipient_send_as", "Remove-RecipientPermission"),
        ("grant_mailbox_send_on_behalf", "Set-Mailbox"),
        ("remove_mailbox_send_on_behalf", "Set-Mailbox"),
    ),
)
def test_worker_ps1_permission_mutations_suppress_cmdlet_output(
    operation: str, cmdlet: str
) -> None:
    source = _WORKER.read_text(encoding="utf-8")
    body = _case_body(source, operation)
    assert cmdlet in body
    assert re.search(rf"\$null\s*=\s*{cmdlet}", body)


def test_worker_ps1_ok_request_requires_hashtable() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    assert "[hashtable]$Result" in source


def _pwsh_runtime_available() -> bool:
    if shutil.which("pwsh") is None:
        return False
    try:
        completed = subprocess.run(
            ["pwsh", "-NoProfile", "-Command", "$true"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _run_pwsh(script: str) -> None:
    completed = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if completed.returncode != 0:
        raise AssertionError(
            completed.stderr.strip() or completed.stdout.strip() or "pwsh failed"
        )


@pytest.mark.skipif(not _pwsh_runtime_available(), reason="pwsh not available")
def test_pwsh_grant_mailbox_full_access_returns_single_hashtable() -> None:
    worker = _WORKER.resolve()
    script = f"""
$ErrorActionPreference = 'Stop'
$env:MONO365_EXCHANGE_WORKER_SKIP_MAIN = '1'
function Add-MailboxPermission {{ [PSCustomObject]@{{ User = 'delegate' }} }}
. '{worker}'
$result = Invoke-AllowedOperation -Operation 'grant_mailbox_full_access' -Arguments @{{
    mailbox_identity = 'mb'
    delegate_identity = 'delegate'
}}
if ($result -is [System.Array]) {{ throw 'result is Object[]' }}
if ($result -isnot [hashtable]) {{ throw 'result is not hashtable' }}
if (-not $result.granted) {{ throw 'missing granted key' }}
"""
    _run_pwsh(script)


@pytest.mark.skipif(not _pwsh_runtime_available(), reason="pwsh not available")
def test_pwsh_grant_recipient_send_as_returns_single_hashtable() -> None:
    worker = _WORKER.resolve()
    script = f"""
$ErrorActionPreference = 'Stop'
$env:MONO365_EXCHANGE_WORKER_SKIP_MAIN = '1'
function Add-RecipientPermission {{ [PSCustomObject]@{{ Trustee = 'delegate' }} }}
. '{worker}'
$result = Invoke-AllowedOperation -Operation 'grant_recipient_send_as' -Arguments @{{
    mailbox_identity = 'mb'
    delegate_identity = 'delegate'
}}
if ($result -is [System.Array]) {{ throw 'result is Object[]' }}
if ($result -isnot [hashtable]) {{ throw 'result is not hashtable' }}
if (-not $result.granted) {{ throw 'missing granted key' }}
"""
    _run_pwsh(script)


def test_worker_ps1_search_delegate_recipients_fixed_lookup_modes() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    assert "Invoke-Expression" not in source
    body = _case_body(source, "search_delegate_recipients")
    assert "Get-EXORecipient" in body
    assert "-Identity $query" in body
    assert "-Anr $query" in body
    assert "-RecipientTypeDetails UserMailbox" in body
    assert "-ResultSize $limit" in body
    assert "-Filter" not in body
    assert "Invoke-Expression" not in body
    assert "UserPrincipalName" not in body
    assert is_known_worker_operation("search_delegate_recipients")

