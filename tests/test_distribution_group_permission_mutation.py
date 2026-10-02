"""Distribution list mutation wrappers and worker.ps1 suppressions."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock

from mono365.exchange.permission_mutation import (
    grant_distribution_group_send_on_behalf,
    grant_recipient_send_as,
    remove_distribution_group_send_on_behalf,
    remove_recipient_send_as,
)
from mono365.exchange.models import ExchangeWorkerResponse
from mono365.exchange.worker import mutation_timeout_s
from mono365.exchange.worker_ops import classify_worker_operation, is_known_worker_operation

_WORKER = Path("mono365/exchange/worker.ps1")


def _ok_worker() -> MagicMock:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse("r", True, result={"ok": True})
    return worker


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


def test_send_as_wrappers_remain_generic() -> None:
    worker = _ok_worker()
    grant_recipient_send_as(
        worker,
        recipient_identity="DL_TEST_MONO365",
        delegate_identity="alex@contoso.com",
    )
    assert worker.request.call_args.args[0] == "grant_recipient_send_as"
    remove_recipient_send_as(
        worker,
        mailbox_identity="DL_TEST_MONO365",
        delegate_identity="alex@contoso.com",
    )
    assert worker.request.call_args.args[0] == "remove_recipient_send_as"


def test_distribution_group_send_on_behalf_wrappers() -> None:
    worker = _ok_worker()
    grant_distribution_group_send_on_behalf(
        worker,
        group_identity="DL_TEST_MONO365",
        delegate_identity="alex@contoso.com",
    )
    worker.request.assert_called_with(
        "grant_distribution_group_send_on_behalf",
        {
            "group_identity": "DL_TEST_MONO365",
            "delegate_identity": "alex@contoso.com",
        },
        timeout_s=mutation_timeout_s(),
    )
    remove_distribution_group_send_on_behalf(
        worker,
        group_identity="DL_TEST_MONO365",
        delegate_identity="alex@contoso.com",
    )
    assert worker.request.call_args.args[0] == "remove_distribution_group_send_on_behalf"
    assert is_known_worker_operation("grant_distribution_group_send_on_behalf")
    assert (
        classify_worker_operation("grant_distribution_group_send_on_behalf").value
        == "mutation"
    )


def test_worker_ps1_distribution_group_mutations_are_incremental() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    assert "Invoke-Expression" not in source
    send_grant = _case_body(source, "grant_recipient_send_as")
    assert "Add-RecipientPermission" in send_grant
    assert re.search(r"\$null\s*=\s*Add-RecipientPermission", send_grant)
    send_remove = _case_body(source, "remove_recipient_send_as")
    assert re.search(r"\$null\s*=\s*Remove-RecipientPermission", send_remove)
    behalf_grant = _case_body(source, "grant_distribution_group_send_on_behalf")
    assert "Set-DistributionGroup" in behalf_grant
    assert "@{Add=" in behalf_grant
    assert re.search(r"\$null\s*=\s*Set-DistributionGroup", behalf_grant)
    assert "Get-DistributionGroup" not in behalf_grant
    behalf_remove = _case_body(source, "remove_distribution_group_send_on_behalf")
    assert "@{Remove=" in behalf_remove
    assert re.search(r"\$null\s*=\s*Set-DistributionGroup", behalf_remove)
    assert "[hashtable]$Result" in source
