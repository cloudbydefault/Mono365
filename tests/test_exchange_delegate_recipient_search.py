"""Exchange ANR delegate recipient search (allow-listed worker read)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mono365.exchange.models import ExchangeWorkerResponse
from mono365.exchange.shared_mailbox_permissions import search_delegate_recipients
from mono365.exchange.worker_ops import (
    classify_worker_operation,
    is_known_worker_operation,
)
from tests.shared_mailbox_delegation_fakes import FakeWorker

ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def test_search_delegate_recipients_is_read_allow_listed() -> None:
    assert is_known_worker_operation("search_delegate_recipients")
    assert classify_worker_operation("search_delegate_recipients").value == "read"


def test_search_delegate_recipients_exact_operation_and_bounded_limit() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        True,
        result={"recipients": []},
    )
    search_delegate_recipients(worker, "alex w", limit=99)
    worker.request.assert_called_once_with(
        "search_delegate_recipients",
        {"query": "alex w", "limit": 25},
        timeout_s=60.0,
    )


def test_search_filters_to_user_mailbox_only() -> None:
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
                    "user_principal_name": "AlexW@contoso.com",
                    "external_directory_object_id": ALEX_ID,
                    "recipient_type_details": "UserMailbox",
                },
                {
                    "exchange_identity": "SMB_TEST_MONO365",
                    "display_name": "SMB_TEST_MONO365",
                    "primary_smtp_address": "smb@contoso.com",
                    "external_directory_object_id": "mb-guid",
                    "recipient_type_details": "SharedMailbox",
                },
                {
                    "exchange_identity": "All Staff",
                    "display_name": "All Staff",
                    "primary_smtp_address": "allstaff@contoso.com",
                    "external_directory_object_id": "dl-guid",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                },
            ]
        },
    )
    results = search_delegate_recipients(worker, "alex")
    assert len(results) == 1
    assert results[0].display_name == "Alex Wilber"
    assert results[0].external_directory_object_id == ALEX_ID


def test_short_query_does_not_call_worker() -> None:
    worker = MagicMock()
    with pytest.raises(ValueError, match="2 characters"):
        search_delegate_recipients(worker, "a")
    worker.request.assert_not_called()


def test_fake_worker_search_does_not_mutate() -> None:
    worker = FakeWorker()
    worker.recipients["alex"] = {
        "identity": "Alex Wilber",
        "display_name": "Alex Wilber",
        "primary_smtp_address": "AlexW@contoso.com",
        "user_principal_name": "AlexW@contoso.com",
        "external_directory_object_id": ALEX_ID,
        "recipient_type_details": "UserMailbox",
    }
    results = search_delegate_recipients(worker, "alex w")
    assert results[0].external_directory_object_id == ALEX_ID
    assert worker.mutation_calls == []
