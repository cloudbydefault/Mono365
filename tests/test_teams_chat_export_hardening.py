"""Milestone A.1 hardening regressions for Teams chat export."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from mono365.teams.export.constants import MAX_RETRY_WAIT_SECONDS
from mono365.teams.export.date_range import freeze_export_window, validate_custom_day_count
from mono365.teams.export.errors import (
    TeamsExportCancelledError,
    TeamsExportError,
    TeamsExportGraphError,
)
from mono365.teams.export.graph_client import TeamsExportGraphClient
from mono365.teams.export.html_plaintext import body_to_plaintext
from mono365.teams.export.message_window import MessageSkipReason, classify_message_for_window
from mono365.teams.export.models import (
    ExportDateRangeKind,
    ExportOutputFormat,
    TeamsExportAuthorization,
    TeamsExportDateSpec,
    TeamsExportRequest,
    VerifiedExportUser,
)
from mono365.teams.export.normalize import normalize_graph_message
from mono365.teams.export.orchestrator import TeamsChatExportOrchestrator
from mono365.teams.export.pagination import validate_get_all_messages_next_link
from mono365.teams.export.paths import safe_chat_transcript_filename

TENANT = "11111111-1111-4111-8111-111111111111"
USER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OTHER_USER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _user() -> VerifiedExportUser:
    return VerifiedExportUser(
        object_id=USER_ID,
        user_principal_name="alex@example.test",
        tenant_id=TENANT,
    )


def _auth() -> TeamsExportAuthorization:
    return TeamsExportAuthorization(tenant_id=TENANT, authorized=True)


def _message(**kwargs: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "m1",
        "chatId": "19:thread@thread.v2",
        "createdDateTime": "2026-06-10T10:00:00Z",
        "lastModifiedDateTime": "2026-06-10T10:00:00Z",
        "messageType": "message",
        "from": {"user": {"id": "u1", "displayName": "Sender"}},
        "body": {"contentType": "text", "content": "hello"},
    }
    base.update(kwargs)
    return base


class _FakeTokenProvider:
    def acquire_token(self, *, force_refresh: bool = False) -> str:
        return "token"


class _FakeHttp:
    def __init__(self, responses: list[tuple[int, dict[str, object], dict[str, str]]]) -> None:
        self._responses = list(responses)

    def get(self, url: str, **kwargs: object) -> MagicMock:
        if kwargs.get("allow_redirects") is not False:
            pass
        if not self._responses:
            raise AssertionError("unexpected GET")
        status, payload, headers = self._responses.pop(0)
        response = MagicMock()
        response.status_code = status
        response.headers = headers
        response.json.return_value = payload
        response.text = json.dumps(payload)
        return response


def test_csv_exports_full_body_not_truncated(tmp_path: Path) -> None:
    long_body = "A" * 1200
    http = _FakeHttp(
        [
            (
                200,
                {
                    "value": [
                        _message(
                            body={"contentType": "text", "content": long_body},
                            id="long",
                        )
                    ]
                },
                {},
            )
        ]
    )
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(_FakeTokenProvider(), http=http),
        local_timezone="UTC",
    )
    result = orchestrator.run(
        TeamsExportRequest(
            user=_user(),
            authorization=_auth(),
            output_formats=frozenset({ExportOutputFormat.MESSAGES_CSV}),
            output_root=tmp_path / "csvonly",
        ),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    assert result.status.value == "complete"
    assert result.final_dir is not None
    csv_text = (result.final_dir / "messages.csv").read_text(encoding="utf-8")
    assert long_body in csv_text
    assert "_jsonl" not in {p.name for p in result.final_dir.iterdir()}


def test_html_body_converted_to_plaintext() -> None:
    text = body_to_plaintext(
        content="<p>Hello<br/>World &amp; all</p>",
        content_type="html",
    )
    assert "Hello" in text
    assert "World & all" in text
    assert "<p>" not in text


def test_next_link_other_user_rejected() -> None:
    link = (
        f"https://graph.microsoft.com/v1.0/users/{OTHER_USER}/chats/getAllMessages"
        "?$skiptoken=x"
    )
    with pytest.raises(ValueError, match="different user"):
        validate_get_all_messages_next_link(link, expected_user_id=USER_ID)


def test_redirect_response_is_error() -> None:
    http = _FakeHttp([(302, {}, {"Location": "https://evil.example"})])
    client = TeamsExportGraphClient(_FakeTokenProvider(), http=http, max_retries=0)
    with pytest.raises(TeamsExportGraphError, match="redirect"):
        list(client.iter_message_pages(USER_ID, filter_expr=None))


def test_repeated_next_link_rejected() -> None:
    user = USER_ID
    link = f"https://graph.microsoft.com/v1.0/users/{user}/chats/getAllMessages?$skiptoken=same"
    page = {
        "value": [],
        "@odata.nextLink": link,
    }
    http = _FakeHttp(
        [
            (200, page, {}),
            (200, {"value": [], "@odata.nextLink": link}, {}),
        ]
    )
    client = TeamsExportGraphClient(_FakeTokenProvider(), http=http)
    with pytest.raises(TeamsExportGraphError, match="repeated"):
        list(client.iter_message_pages(user, filter_expr=None))


def test_malformed_graph_response_errors() -> None:
    http = _FakeHttp([(200, {"oops": True}, {})])
    client = TeamsExportGraphClient(_FakeTokenProvider(), http=http)
    with pytest.raises(TeamsExportGraphError, match="missing"):
        list(client.iter_message_pages(USER_ID, filter_expr=None))


def test_empty_page_with_next_link_counts_as_page() -> None:
    user = USER_ID
    nxt = f"https://graph.microsoft.com/v1.0/users/{user}/chats/getAllMessages?$skiptoken=a"
    http = _FakeHttp(
        [
            (200, {"value": [], "@odata.nextLink": nxt}, {}),
            (200, {"value": [_message()]}, {}),
        ]
    )
    client = TeamsExportGraphClient(_FakeTokenProvider(), http=http)
    pages = list(client.iter_message_pages(user, filter_expr=None))
    assert len(pages) == 2
    assert pages[0] == ()


def test_chat_filename_hash_collision_resistant() -> None:
    a = safe_chat_transcript_filename("19:aaa@thread.v2")
    b = safe_chat_transcript_filename("19:bbb@thread.v2")
    assert a != b
    assert a.endswith(".html")
    assert "CON" != a.split(".", 1)[0].upper()


def test_missing_timestamp_kept_for_all_history() -> None:
    window = freeze_export_window(
        TeamsExportDateSpec(kind=ExportDateRangeKind.ALL),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    payload = _message()
    payload.pop("createdDateTime")
    message = normalize_graph_message(payload)
    assert classify_message_for_window(message, window) is MessageSkipReason.KEEP


def test_dst_boundary_custom_dates() -> None:
    frozen = datetime(2025, 3, 30, 12, 0, tzinfo=timezone.utc)
    window = freeze_export_window(
        TeamsExportDateSpec(
            kind=ExportDateRangeKind.CUSTOM_DATES,
            custom_start=date(2025, 3, 29),
            custom_end=date(2025, 3, 30),
        ),
        frozen_at=frozen,
        local_tz="Europe/Oslo",
    )
    tz = ZoneInfo("Europe/Oslo")
    assert window.created_start_utc == datetime(2025, 3, 29, tzinfo=tz).astimezone(timezone.utc)
    assert window.created_end_exclusive_utc == datetime(2025, 3, 31, tzinfo=tz).astimezone(
        timezone.utc
    )


def test_custom_day_count_upper_bound() -> None:
    with pytest.raises(TeamsExportError):
        validate_custom_day_count(36501)


def test_retry_after_budget_exceeded(tmp_path: Path) -> None:
    http = _FakeHttp([(429, {}, {"Retry-After": "9999"})])
    client = TeamsExportGraphClient(
        _FakeTokenProvider(),
        http=http,
        max_retries=5,
        max_retry_wait=MAX_RETRY_WAIT_SECONDS,
        sleep=lambda _s: None,
    )
    with pytest.raises(TeamsExportGraphError, match="retry wait"):
        list(client.iter_message_pages(USER_ID, filter_expr=None))


def test_cancellation_during_retry_backoff() -> None:
    calls = {"n": 0}

    def cancel() -> bool:
        calls["n"] += 1
        return calls["n"] >= 1

    def slow_sleep(_seconds: float) -> None:
        time.sleep(0.01)

    http = _FakeHttp([(429, {}, {"Retry-After": "5"})])
    client = TeamsExportGraphClient(
        _FakeTokenProvider(),
        http=http,
        max_retries=5,
        sleep=slow_sleep,
    )
    with pytest.raises(TeamsExportCancelledError):
        list(client.iter_message_pages(USER_ID, filter_expr=None, cancel_check=cancel))


def test_writer_close_failure_not_complete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    http = _FakeHttp([(200, {"value": [_message()]}, {})])
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(_FakeTokenProvider(), http=http),
        local_timezone="UTC",
    )

    from mono365.teams.export.writers import json_writer

    original_close = json_writer.StreamingRawJsonArrayWriter.close

    def boom(self) -> None:
        raise OSError("close failed")

    monkeypatch.setattr(json_writer.StreamingRawJsonArrayWriter, "close", boom)
    result = orchestrator.run(
        TeamsExportRequest(
            user=_user(),
            authorization=_auth(),
            output_root=tmp_path / "closefail",
        ),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    assert result.status.value in {"failed", "partial"}
    assert result.final_dir is None
    json_writer.StreamingRawJsonArrayWriter.close = original_close


def test_html_only_export_without_raw_jsonl(tmp_path: Path) -> None:
    http = _FakeHttp([(200, {"value": [_message()]}, {})])
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(_FakeTokenProvider(), http=http),
        local_timezone="UTC",
    )
    result = orchestrator.run(
        TeamsExportRequest(
            user=_user(),
            authorization=_auth(),
            output_formats=frozenset(
                {ExportOutputFormat.CHAT_TRANSCRIPTS, ExportOutputFormat.INDEX_HTML}
            ),
            output_root=tmp_path / "htmlonly",
        ),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    assert result.final_dir is not None
    names = {p.name for p in result.final_dir.iterdir()}
    assert "_jsonl" not in names
    assert "messages.raw.json" not in names
    assert (result.final_dir / "chats").is_dir()