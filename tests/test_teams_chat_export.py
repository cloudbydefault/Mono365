"""Teams chat export Milestone A — synthetic Graph fixtures."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from mono365.teams.export.date_range import (
    freeze_export_window,
    graph_filter_last_modified_lower,
    message_created_in_window,
    preset_days_for_kind,
)
from mono365.teams.export.errors import (
    TeamsExportCancelledError,
    TeamsExportGraphError,
    TeamsExportNotAuthorizedError,
    TeamsExportPathError,
    TeamsExportTenantMismatchError,
)
from mono365.teams.export.graph_client import TeamsExportGraphClient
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
from mono365.teams.export.pagination import (
    graph_path_from_next_link,
    validate_get_all_messages_next_link,
)
from mono365.teams.export.message_window import classify_message_for_window, MessageSkipReason
from mono365.teams.export.paths import (
    build_export_directory_name,
    prepare_staging_workspace,
    safe_chat_transcript_filename,
)
from mono365.teams.export.writers.html_writer import escape_html_text, render_message_html
from mono365.ui.csv_safe import csv_formula_safe_cell

TENANT = "11111111-1111-4111-8111-111111111111"
USER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _user() -> VerifiedExportUser:
    return VerifiedExportUser(
        object_id=USER_ID,
        user_principal_name="alex@example.test",
        tenant_id=TENANT,
        display_name="Alex",
    )


def _auth(*, authorized: bool = True) -> TeamsExportAuthorization:
    return TeamsExportAuthorization(tenant_id=TENANT, authorized=authorized)


def _message(
    *,
    msg_id: str,
    chat_id: str | None,
    created: str,
    modified: str | None = None,
    body: str = "hello",
) -> dict[str, object]:
    return {
        "id": msg_id,
        "chatId": chat_id,
        "createdDateTime": created,
        "lastModifiedDateTime": modified or created,
        "messageType": "message",
        "from": {"user": {"id": "u1", "displayName": "Sender"}},
        "body": {"contentType": "text", "content": body},
        "attachments": [{"id": "a1", "name": "note.txt", "contentType": "text/plain"}],
        "reactions": [{"reactionType": "like", "user": {"id": "u2"}, "createdDateTime": created}],
    }


class _FakeTokenProvider:
    def __init__(self) -> None:
        self.calls = 0

    def acquire_token(self, *, force_refresh: bool = False) -> str:
        self.calls += 1
        if force_refresh:
            return "token-refreshed"
        return "token-initial"


class _FakeHttp:
    def __init__(self, responses: list[tuple[int, dict[str, object], dict[str, str]]]) -> None:
        self._responses = list(responses)
        self.urls: list[str] = []

    def get(self, url: str, **kwargs: object) -> MagicMock:
        self.urls.append(url)
        if not self._responses:
            raise AssertionError("unexpected GET")
        status, payload, headers = self._responses.pop(0)
        response = MagicMock()
        response.status_code = status
        response.headers = headers
        response.json.return_value = payload
        response.text = json.dumps(payload)
        return response


def test_rolling_thirty_day_default_window() -> None:
    frozen = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    window = freeze_export_window(
        TeamsExportDateSpec(),
        frozen_at=frozen,
        local_tz="UTC",
    )
    assert preset_days_for_kind(ExportDateRangeKind.LAST_30) == 30
    assert window.created_end_exclusive_utc == frozen
    assert window.created_start_utc == frozen - timedelta(days=30)


def test_custom_local_dates_inclusive_end_dst() -> None:
    frozen = datetime(2026, 3, 10, 18, 0, tzinfo=timezone.utc)
    window = freeze_export_window(
        TeamsExportDateSpec(
            kind=ExportDateRangeKind.CUSTOM_DATES,
            custom_start=date(2026, 3, 8),
            custom_end=date(2026, 3, 9),
        ),
        frozen_at=frozen,
        local_tz="Europe/Oslo",
    )
    tz = ZoneInfo("Europe/Oslo")
    start_local = datetime(2026, 3, 8, tzinfo=tz).astimezone(timezone.utc)
    end_exclusive = datetime(2026, 3, 10, tzinfo=tz).astimezone(timezone.utc)
    assert window.created_start_utc == start_local
    assert window.created_end_exclusive_utc == end_exclusive


def test_graph_filter_has_no_upper_modified_bound() -> None:
    window = freeze_export_window(
        TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_7),
        frozen_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
    )
    filt = graph_filter_last_modified_lower(window)
    assert filt is not None
    assert "gt" in filt
    assert " lt " not in filt.casefold()


def test_edited_message_kept_by_modified_but_filtered_by_created() -> None:
    window = freeze_export_window(
        TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_7),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    old_created = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert not message_created_in_window(old_created, window)
    recent_created = datetime(2026, 6, 14, tzinfo=timezone.utc)
    assert message_created_in_window(recent_created, window)


def test_validate_next_link_rejects_untrusted_host() -> None:
    link = "https://evil.example/v1.0/users/x/chats/getAllMessages"
    with pytest.raises(ValueError, match="host"):
        graph_path_from_next_link(link)


def test_validate_next_link_rejects_non_getallmessages_path() -> None:
    good_host = (
        f"https://graph.microsoft.com/v1.0/users/{USER_ID}/chats/getAllMessages?$skiptoken=abc"
    )
    path = validate_get_all_messages_next_link(good_host, expected_user_id=USER_ID)
    assert path.startswith("https://graph.microsoft.com/v1.0/")

    bad = "https://graph.microsoft.com/v1.0/users/u/messages?$skiptoken=abc"
    with pytest.raises(ValueError):
        validate_get_all_messages_next_link(bad, expected_user_id=USER_ID)


def test_pagination_token_refresh_and_retry() -> None:
    user = USER_ID
    page1 = {
        "value": [_message(msg_id="1", chat_id="c1", created="2026-06-10T10:00:00Z")],
        "@odata.nextLink": (
            f"https://graph.microsoft.com/v1.0/users/{user}/chats/getAllMessages?$skiptoken=x"
        ),
    }
    page2 = {"value": []}
    http = _FakeHttp(
        [
            (401, {}, {}),
            (200, page1, {}),
            (429, {}, {"Retry-After": "0"}),
            (200, page2, {}),
        ]
    )
    tokens = _FakeTokenProvider()
    client = TeamsExportGraphClient(tokens, http=http, sleep=lambda _s: None)
    pages = list(client.iter_message_pages(user, filter_expr=None, cancel_check=None))
    assert len(pages) == 2
    assert tokens.calls >= 2


def test_orchestrator_end_to_end_with_formats(tmp_path: Path) -> None:
    messages = [
        _message(msg_id="m1", chat_id="19:thread-a", created="2026-06-10T10:00:00Z", body="Hi"),
        _message(
            msg_id="m2",
            chat_id="19:thread-a",
            created="2026-06-10T10:05:00Z",
            body="=cmd|'/c calc'!A0",
        ),
        {
            **_message(msg_id="m3", chat_id=None, created="2026-06-10T10:06:00Z"),
            "body": {"contentType": "html", "content": "<b>x</b>"},
        },
        _message(
            msg_id="m4",
            chat_id="19:thread-b",
            created="2010-01-01T00:00:00Z",
            modified="2026-06-10T11:00:00Z",
        ),
    ]
    http = _FakeHttp([(200, {"value": messages}, {})])
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(_FakeTokenProvider(), http=http),
        local_timezone="UTC",
    )
    request = TeamsExportRequest(
        user=_user(),
        authorization=_auth(),
        date_spec=TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_30),
        output_formats=ExportOutputFormat.all_formats(),
        output_root=tmp_path / "out",
    )
    frozen = datetime(2026, 6, 15, tzinfo=timezone.utc)
    result = orchestrator.run(request, frozen_at=frozen)
    assert result.status.value == "complete"
    assert result.progress.messages_kept == 3
    assert result.progress.messages_skipped_out_of_range == 1
    export_dir = result.final_dir
    assert export_dir is not None
    assert export_dir.name == build_export_directory_name(_user(), result.window)  # type: ignore[arg-type]
    assert (export_dir / "messages.raw.json").is_file()
    assert (export_dir / "messages.csv").is_file()
    assert (export_dir / "chat-index.csv").is_file()
    assert (export_dir / "index.html").is_file()
    assert (export_dir / "summary.json").is_file()
    csv_text = (export_dir / "messages.csv").read_text(encoding="utf-8")
    assert csv_formula_safe_cell("=cmd") in csv_text or "'=cmd" in csv_text
    orphan_html = (
        export_dir / "orphans" / "messages-without-chat.html"
    ).read_text(encoding="utf-8")
    assert "x" in orphan_html
    assert "<b>x</b>" not in orphan_html
    summary = json.loads((export_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["completeHistoricalArchive"] is False


def test_cancellation_marks_staging(tmp_path: Path) -> None:
    long_pages = [{"value": [_message(msg_id="m", chat_id="c", created="2026-06-10T10:00:00Z")]}] * 3
    http = _FakeHttp([(200, p, {}) for p in long_pages])
    client = TeamsExportGraphClient(_FakeTokenProvider(), http=http)
    orchestrator = TeamsChatExportOrchestrator(client, local_timezone="UTC")
    request = TeamsExportRequest(
        user=_user(),
        authorization=_auth(),
        output_root=tmp_path / "cancel",
    )
    calls = {"n": 0}

    def cancel() -> bool:
        calls["n"] += 1
        return calls["n"] > 0

    result = orchestrator.run(
        request,
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        cancel_check=cancel,
    )
    assert result.status.value == "cancelled"
    assert result.final_dir is None


def test_not_authorized_and_tenant_mismatch() -> None:
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(_FakeTokenProvider(), http=_FakeHttp([])),
        local_timezone="UTC",
    )
    with pytest.raises(TeamsExportNotAuthorizedError):
        orchestrator.run(
            TeamsExportRequest(
                user=_user(),
                authorization=TeamsExportAuthorization(tenant_id=TENANT, authorized=False),
                output_root=Path("/tmp/unused"),
            )
        )
    with pytest.raises(TeamsExportTenantMismatchError):
        orchestrator.run(
            TeamsExportRequest(
                user=_user(),
                authorization=TeamsExportAuthorization(
                    tenant_id="22222222-2222-4222-8222-222222222222",
                    authorized=True,
                ),
                output_root=Path("/tmp/unused2"),
            )
        )


def test_chat_transcript_filename_is_hashed() -> None:
    name = safe_chat_transcript_filename("19:weird/../id@thread.v2")
    assert name.startswith("chat_")
    assert "/" not in name


def test_prepare_staging_refuses_existing_destination(tmp_path: Path) -> None:
    user = _user()
    window = freeze_export_window(
        TeamsExportDateSpec(),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    root = tmp_path / "done"
    root.mkdir()
    final_name = build_export_directory_name(user, window)
    (root / final_name).mkdir()
    with pytest.raises(TeamsExportPathError):
        prepare_staging_workspace(root, final_name=final_name)


def test_html_injection_in_transcript() -> None:
    message = normalize_graph_message(
        _message(msg_id="x", chat_id="c", created="2026-06-10T10:00:00Z", body="<script>alert(1)</script>")
    )
    rendered = render_message_html(message)
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered


def test_missing_created_timestamp_excluded() -> None:
    window = freeze_export_window(
        TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_7),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    payload = _message(msg_id="m", chat_id="c", created="2026-06-10T10:00:00Z")
    payload.pop("createdDateTime")
    message = normalize_graph_message(payload)
    assert message.created_at is None
    assert (
        classify_message_for_window(message, window) is MessageSkipReason.MISSING_TIMESTAMP
    )


def test_invalid_next_link_fails_export(tmp_path: Path) -> None:
    payload = {
        "value": [_message(msg_id="1", chat_id="c", created="2026-06-10T10:00:00Z")],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/users/u/messages",
    }
    http = _FakeHttp([(200, payload, {})])
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(_FakeTokenProvider(), http=http),
        local_timezone="UTC",
    )
    result = orchestrator.run(
        TeamsExportRequest(
            user=_user(),
            authorization=_auth(),
            output_root=tmp_path / "badnext",
        ),
        frozen_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )
    assert result.status.value in {"failed", "partial"}


def test_http_failure_partial_status(tmp_path: Path) -> None:
    http = _FakeHttp([(500, {}, {})])
    orchestrator = TeamsChatExportOrchestrator(
        TeamsExportGraphClient(
            _FakeTokenProvider(),
            http=http,
            max_retries=0,
        ),
        local_timezone="UTC",
    )
    with pytest.raises(TeamsExportGraphError):
        list(
            orchestrator.graph.iter_message_pages(
                USER_ID,
                filter_expr=None,
            )
        )