"""Distribution list search worker and Python wrappers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mono365.exchange.distribution_group_permissions import (
    list_distribution_groups,
    search_distribution_groups,
)
from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import ExchangeWorkerResponse
from mono365.exchange.worker_ops import classify_worker_operation, is_known_worker_operation
from tests.distribution_group_delegation_fakes import (
    DL_ID,
    DL_SMTP,
    DYN_ID,
    DYN_SMTP,
    MESG_ID,
    seed_distribution_groups,
)
from tests.shared_mailbox_delegation_fakes import FakeWorker, denied, seed_standard

_WORKER = Path("mono365/exchange/worker.ps1")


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


def test_worker_search_distribution_groups_fixed_lookup() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    body = _case_body(source, "search_distribution_groups")
    assert "Get-DistributionGroup" in body
    assert "-Identity $query" in body
    assert "-Anr $query" in body
    assert "-ResultSize $limit" in body
    assert "-Filter" not in body
    assert "Invoke-Expression" not in source
    assert "Test-IsRecipientNotFoundError -ErrorRecord $_" in body
    assert "MailUniversalDistributionGroup" in body
    assert "MailUniversalSecurityGroup" in body
    assert is_known_worker_operation("search_distribution_groups")
    assert classify_worker_operation("search_distribution_groups").value == "read"


def test_partial_anr_group_search() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = search_distribution_groups(worker, "DL_TEST")
    assert any(item.exchange_identity == DL_ID for item in results)
    assert all(not item.is_dynamic for item in results)


def test_exact_smtp_group_search() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = search_distribution_groups(worker, DL_SMTP)
    assert len(results) == 1
    assert results[0].exchange_identity == DL_ID


def test_mail_enabled_security_group_result() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = search_distribution_groups(worker, "MESG_TEST")
    assert any(item.exchange_identity == MESG_ID for item in results)
    assert any(
        item.recipient_type_details == "MailUniversalSecurityGroup" for item in results
    )


def test_dynamic_group_filtered_from_anr() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = search_distribution_groups(worker, "DYN_TEST")
    assert results == ()


def test_exact_dynamic_group_returned_for_ui_block() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = search_distribution_groups(worker, DYN_SMTP)
    assert len(results) == 1
    assert results[0].is_dynamic is True
    assert results[0].recipient_type_details == "DynamicDistributionGroup"


def test_duplicate_object_id_deduped() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        True,
        result={
            "groups": [
                {
                    "exchange_identity": "DL1",
                    "display_name": "One",
                    "alias": "one",
                    "primary_smtp_address": "one@contoso.com",
                    "external_directory_object_id": "same-id",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                },
                {
                    "exchange_identity": "DL2",
                    "display_name": "Two",
                    "alias": "two",
                    "primary_smtp_address": "two@contoso.com",
                    "external_directory_object_id": "same-id",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                },
            ]
        },
    )
    results = search_distribution_groups(worker, "dl")
    assert len(results) == 1


def test_missing_exact_group_empty() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = search_distribution_groups(worker, "missing@contoso.com")
    assert results == ()


def test_rbac_error_propagates() -> None:
    worker = MagicMock()
    worker.request.return_value = denied()
    with pytest.raises(ExchangeError):
        search_distribution_groups(worker, "DL")


def test_session_error_propagates() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        False,
        error_code="session",
        error_message="Exchange session is broken.",
        ambiguity=True,
    )
    with pytest.raises(ExchangeError):
        search_distribution_groups(worker, "DL")


def test_max_25_results() -> None:
    worker = MagicMock()
    rows = [
        {
            "exchange_identity": f"DL{index}",
            "display_name": f"DL{index}",
            "alias": f"dl{index}",
            "primary_smtp_address": f"dl{index}@contoso.com",
            "external_directory_object_id": f"oid-{index}",
            "recipient_type_details": "MailUniversalDistributionGroup",
        }
        for index in range(40)
    ]
    worker.request.return_value = ExchangeWorkerResponse(
        "r", True, result={"groups": rows}
    )
    results = search_distribution_groups(worker, "DL", limit=25)
    assert len(results) == 25


def test_worker_list_distribution_groups_fixed_lookup() -> None:
    source = _WORKER.read_text(encoding="utf-8")
    body = _case_body(source, "list_distribution_groups")
    assert "Get-DistributionGroup" in body
    assert "-ResultSize Unlimited" in body
    assert "-Filter" not in body
    assert "Invoke-Expression" not in source
    assert "MailUniversalDistributionGroup" in body
    assert "MailUniversalSecurityGroup" in body
    assert "ConvertTo-DistributionGroupSearchRow" in body
    assert is_known_worker_operation("list_distribution_groups")
    assert classify_worker_operation("list_distribution_groups").value == "read"


def test_list_distribution_groups_returns_supported_only() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = list_distribution_groups(worker)
    identities = {item.exchange_identity for item in results}
    assert DL_ID in identities
    assert MESG_ID in identities
    assert DYN_ID not in identities
    assert all(not item.is_dynamic for item in results)


def test_list_distribution_groups_mail_enabled_security_group() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    results = list_distribution_groups(worker)
    assert any(
        item.recipient_type_details == "MailUniversalSecurityGroup" for item in results
    )


def test_list_distribution_groups_dedupes_by_object_id() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        True,
        result={
            "groups": [
                {
                    "exchange_identity": "DL1",
                    "display_name": "One",
                    "alias": "one",
                    "primary_smtp_address": "one@contoso.com",
                    "external_directory_object_id": "same-id",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                },
                {
                    "exchange_identity": "DL2",
                    "display_name": "Two",
                    "alias": "two",
                    "primary_smtp_address": "two@contoso.com",
                    "external_directory_object_id": "same-id",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                },
            ]
        },
    )
    results = list_distribution_groups(worker)
    assert len(results) == 1


def test_list_distribution_groups_empty_tenant() -> None:
    worker = FakeWorker()
    seed_standard(worker)
    results = list_distribution_groups(worker)
    assert results == ()


def test_list_distribution_groups_rbac_error_propagates() -> None:
    worker = MagicMock()
    worker.request.return_value = denied()
    with pytest.raises(ExchangeError):
        list_distribution_groups(worker)


def test_list_distribution_groups_session_error_propagates() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        False,
        error_code="session",
        error_message="Exchange session is broken.",
        ambiguity=True,
    )
    with pytest.raises(ExchangeError):
        list_distribution_groups(worker)
