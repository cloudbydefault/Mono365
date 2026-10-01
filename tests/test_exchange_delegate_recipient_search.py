"""Exchange delegate recipient search (allow-listed worker read)."""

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
ALEX_UPN = "alex.wilber@contoso.com"
ALEX_SMTP = "AlexW@contoso.com"


def _user_mailbox_row(**overrides) -> dict:
    row = {
        "identity": "Alex Wilber",
        "display_name": "Alex Wilber",
        "primary_smtp_address": ALEX_SMTP,
        "user_principal_name": ALEX_UPN,
        "external_directory_object_id": ALEX_ID,
        "recipient_type_details": "UserMailbox",
    }
    row.update(overrides)
    return row


def test_search_delegate_recipients_is_read_allow_listed() -> None:
    assert is_known_worker_operation("search_delegate_recipients")
    assert classify_worker_operation("search_delegate_recipients").value == "read"


def test_anr_path_alex_w_calls_worker_with_query() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r", True, result={"recipients": []}
    )
    search_delegate_recipients(worker, "alex w", limit=99)
    worker.request.assert_called_once_with(
        "search_delegate_recipients",
        {"query": "alex w", "limit": 25},
        timeout_s=60.0,
    )


def test_anr_path_alex_calls_worker() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r", True, result={"recipients": []}
    )
    search_delegate_recipients(worker, "alex")
    assert worker.request.call_args.args[1]["query"] == "alex"


def test_exact_email_path_calls_worker_with_full_address() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r", True, result={"recipients": []}
    )
    search_delegate_recipients(worker, "alex.wilber@contoso.com")
    worker.request.assert_called_once_with(
        "search_delegate_recipients",
        {"query": "alex.wilber@contoso.com", "limit": 25},
        timeout_s=60.0,
    )


def test_exact_upn_user_mailbox_selectable_via_fake() -> None:
    worker = FakeWorker()
    worker.recipients["upn"] = _user_mailbox_row()
    results = search_delegate_recipients(worker, ALEX_UPN)
    assert len(results) == 1
    assert results[0].user_principal_name == ALEX_UPN


def test_exact_smtp_user_mailbox_selectable_via_fake() -> None:
    worker = FakeWorker()
    worker.recipients["smtp"] = _user_mailbox_row()
    results = search_delegate_recipients(worker, ALEX_SMTP)
    assert len(results) == 1
    assert results[0].primary_smtp_address == ALEX_SMTP


def test_exact_shared_mailbox_returns_empty() -> None:
    worker = FakeWorker()
    worker.recipients["smb"] = _user_mailbox_row(
        identity="SMB_TEST",
        display_name="SMB_TEST",
        primary_smtp_address="smb@contoso.com",
        user_principal_name="smb@contoso.com",
        external_directory_object_id="mb-guid",
        recipient_type_details="SharedMailbox",
    )
    results = search_delegate_recipients(worker, "smb@contoso.com")
    assert results == ()


def test_exact_nonexistent_identity_returns_empty() -> None:
    worker = FakeWorker()
    results = search_delegate_recipients(worker, "missing.user@contoso.com")
    assert results == ()


def test_blank_query_does_not_call_worker() -> None:
    worker = MagicMock()
    with pytest.raises(ValueError, match="2 characters"):
        search_delegate_recipients(worker, "   ")
    worker.request.assert_not_called()


def test_short_query_does_not_call_worker() -> None:
    worker = MagicMock()
    with pytest.raises(ValueError, match="2 characters"):
        search_delegate_recipients(worker, "a")
    worker.request.assert_not_called()


def test_search_filters_anr_results_to_user_mailbox_only() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        True,
        result={
            "recipients": [
                {
                    "exchange_identity": "Alex Wilber",
                    "display_name": "Alex Wilber",
                    "primary_smtp_address": ALEX_SMTP,
                    "user_principal_name": ALEX_UPN,
                    "external_directory_object_id": ALEX_ID,
                    "recipient_type_details": "UserMailbox",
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
    assert results[0].external_directory_object_id == ALEX_ID


def test_anr_result_selectable_without_user_principal_name() -> None:
    worker = MagicMock()
    worker.request.return_value = ExchangeWorkerResponse(
        "r",
        True,
        result={
            "recipients": [
                {
                    "exchange_identity": "Alex Wilber",
                    "display_name": "Alex Wilber",
                    "primary_smtp_address": ALEX_SMTP,
                    "user_principal_name": None,
                    "external_directory_object_id": ALEX_ID,
                    "recipient_type_details": "UserMailbox",
                }
            ]
        },
    )
    results = search_delegate_recipients(worker, "alex w")
    assert len(results) == 1
    assert results[0].user_principal_name is None
    assert results[0].primary_smtp_address == ALEX_SMTP
    assert results[0].external_directory_object_id == ALEX_ID
    from mono365.ui.exchange_delegate_selector import delegate_result_selectable

    assert delegate_result_selectable(results[0])


def test_fake_worker_anr_search_does_not_mutate() -> None:
    worker = FakeWorker()
    worker.recipients["alex"] = _user_mailbox_row()
    results = search_delegate_recipients(worker, "alex w")
    assert results[0].external_directory_object_id == ALEX_ID
    assert worker.mutation_calls == []
