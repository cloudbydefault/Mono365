"""Milestone C.1 — live export path, HTTP transport, auth lifecycle."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from mono365.actions.audit import ActionAuditStore
from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.export.auth.client_credentials import TeamsExportClientCredentialsProvider
from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.errors import TeamsExportAuthError, TeamsExportCancelledError
from mono365.teams.export.graph_client import TeamsExportGraphClient
from mono365.teams.export.http_session import (
    TeamsExportGraphHttpSession,
    create_teams_export_graph_http_session,
)
from mono365.teams.export.live_authorization import (
    LiveExportAuthorizationGrant,
    build_confirmed_snapshot,
)
from mono365.teams.export.live_run import (
    LiveExportRuntimeAccessor,
    build_operation_context,
    execute_teams_export_run,
)
from mono365.teams.export.models import (
    ExportDateRangeKind,
    ExportOutputFormat,
    TeamsExportAuthorization,
    TeamsExportDateSpec,
    TeamsExportRequest,
    TeamsExportStatus,
    VerifiedExportUser,
)
from mono365.teams.export.operation_context import ExportRuntimeBinding
from mono365.teams.export.auth.client_credentials import TeamsExportProviderIdentity
from tests.test_teams_export_deployment import EXPORT_CLIENT, MONO_CLIENT, TENANT, _deployment, _export_config

USER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


class _PagingHttp:
    def __init__(self, responses: list[tuple[int, dict[str, object], dict[str, str]]]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.closed = False

    def get(self, url: str, **kwargs: object) -> MagicMock:
        self.calls += 1
        if not self._responses:
            raise RuntimeError("no more responses")
        status, body, headers = self._responses.pop(0)
        response = MagicMock()
        response.status_code = status
        response.headers = headers
        response.json.return_value = body
        return response

    def close(self) -> None:
        self.closed = True


class _Token401ThenOk:
    def __init__(self) -> None:
        self.acquires: list[bool] = []

    def acquire_token(self, *, force_refresh: bool = False) -> str:
        self.acquires.append(force_refresh)
        if force_refresh:
            return "refreshed"
        return "initial"


def test_graph_http_session_enforces_timeout_and_no_redirects() -> None:
    session = create_teams_export_graph_http_session()
    captured: dict[str, object] = {}
    original = requests.Session.request

    def recording_request(self, method, url, **kwargs):
        captured.update(kwargs)
        response = MagicMock()
        response.status_code = 200
        response.headers = {}
        response.json.return_value = {"value": []}
        return response

    requests.Session.request = recording_request  # type: ignore[method-assign]
    try:
        client = TeamsExportGraphClient(_Token401ThenOk(), http=session)
        list(client.iter_message_pages(USER_ID, filter_expr=None))
    finally:
        requests.Session.request = original  # type: ignore[method-assign]
    assert captured.get("allow_redirects") is False
    assert captured.get("timeout") == (5.0, 120.0)


def test_graph_401_triggers_force_refresh_token() -> None:
    http = _PagingHttp(
        [
            (401, {}, {}),
            (200, {"value": []}, {}),
        ]
    )
    tokens = _Token401ThenOk()
    client = TeamsExportGraphClient(tokens, http=http)
    list(client.iter_message_pages(USER_ID, filter_expr=None))
    assert tokens.acquires == [False, True]


def test_msal_remove_tokens_for_client_no_args_required() -> None:
    app = MagicMock()
    app.acquire_token_for_client.return_value = {"access_token": "tok"}
    app.remove_tokens_for_client = MagicMock()
    provider = TeamsExportClientCredentialsProvider(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        app_factory=lambda **kwargs: app,
    )
    provider.acquire_token(force_refresh=True)
    app.remove_tokens_for_client.assert_called_once_with()


def test_msal_force_refresh_fails_when_cache_clear_unavailable() -> None:
    app = MagicMock(spec=["acquire_token_for_client"])
    app.acquire_token_for_client.return_value = {"access_token": "tok"}
    provider = TeamsExportClientCredentialsProvider(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        app_factory=lambda **kwargs: app,
    )
    with pytest.raises(TeamsExportAuthError, match="Token cache cannot be cleared"):
        provider.acquire_token(force_refresh=True)


def _graph_service() -> MagicMock:
    service = MagicMock()
    service.session = _session()
    service.generation = 1
    return service


def _session() -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.SIGN_IN}),
        connected_at=datetime.now(timezone.utc),
        operator=OperatorIdentity(
            object_id="op-1",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
    )


def _authorized_request(tmp_path: Path) -> tuple[TeamsExportRequest, LiveExportAuthorizationGrant]:
    date_spec = TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_7)
    frozen = freeze_export_window(date_spec, local_tz="UTC")
    request = TeamsExportRequest(
        user=VerifiedExportUser(
            object_id=USER_ID,
            user_principal_name="alex@example.test",
            tenant_id=TENANT,
            display_name="Alex",
        ),
        authorization=TeamsExportAuthorization(tenant_id=TENANT, authorized=False),
        date_spec=date_spec,
        output_formats=frozenset(
            {ExportOutputFormat.MESSAGES_CSV, ExportOutputFormat.SUMMARY_JSON}
        ),
        output_root=tmp_path,
        frozen_window=frozen,
    )
    provider = TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT)
    snapshot = build_confirmed_snapshot(
        request,
        deployment=_deployment(),
        export_config=_export_config(),
        session=_session(),
        session_generation=1,
        provider_identity=provider,
    )
    grant = LiveExportAuthorizationGrant(snapshot=snapshot)
    return request, grant


def test_end_to_end_live_run_writes_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    created = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc).isoformat()
    message = {
        "id": "m1",
        "chatId": "c1",
        "createdDateTime": created,
        "lastModifiedDateTime": created,
        "messageType": "message",
        "from": {"user": {"id": "u1", "displayName": "Sender"}},
        "body": {"contentType": "text", "content": "hello"},
    }
    http = _PagingHttp([(200, {"value": [message]}, {})])

    class _ProviderFactory:
        def __call__(self, **kwargs: object) -> MagicMock:
            app = MagicMock()
            app.acquire_token_for_client.return_value = {"access_token": "graph-token"}
            app.remove_tokens_for_client = MagicMock()
            return app

    created_sessions: list[TeamsExportGraphHttpSession] = []
    real_factory = create_teams_export_graph_http_session

    def track_session(**kwargs: object) -> TeamsExportGraphHttpSession:
        session = real_factory(**kwargs)
        created_sessions.append(session)
        return session

    monkeypatch.setattr(
        "mono365.teams.export.live_run.create_teams_export_graph_http_session",
        track_session,
    )
    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportClientCredentialsProvider",
        lambda **kwargs: TeamsExportClientCredentialsProvider(
            **kwargs,
            app_factory=_ProviderFactory(),
        ),
    )
    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportGraphClient",
        lambda provider, **kwargs: TeamsExportGraphClient(provider, http=http),
    )

    service = _graph_service()
    binding = ExportRuntimeBinding()
    deployment = _deployment()
    export_config = _export_config()
    binding.update(deployment, export_config)
    request, grant = _authorized_request(tmp_path)
    context = build_operation_context(
        run_token=1,
        deployment=deployment,
        export_config=export_config,
        session_generation=1,
        operator_object_id="op-1",
    )
    runtime = LiveExportRuntimeAccessor(service)
    outcome = execute_teams_export_run(
        request=request,
        grant=grant,
        binding=binding,
        client_secret="secret",
        local_timezone="UTC",
        context=context,
        runtime=runtime,
        audit_store=None,
        formats_label="messages_csv",
        date_scope_label="Last 7 days",
    )
    assert outcome.result.status is TeamsExportStatus.COMPLETE
    assert outcome.result.final_dir is not None
    assert (outcome.result.final_dir / "messages.csv").is_file()
    assert created_sessions
    assert http.closed is False  # client used injected http, session wrapper still closed in finally


def test_cancellation_during_slow_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request, grant = _authorized_request(tmp_path)

    class _SlowHttp:
        def get(self, url: str, **kwargs: object) -> MagicMock:
            time.sleep(0.05)
            response = MagicMock()
            response.status_code = 200
            response.headers = {}
            response.json.return_value = {"value": []}
            return response

        def close(self) -> None:
            pass

    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportGraphClient",
        lambda provider, **kwargs: TeamsExportGraphClient(provider, http=_SlowHttp()),
    )
    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportClientCredentialsProvider",
        lambda **kwargs: type(
            "P",
            (),
            {
                "acquire_token": lambda *a, **k: "tok",
                "clear": lambda *a, **k: None,
                "identity": TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT),
            },
        )(),
    )
    service = _graph_service()
    binding = ExportRuntimeBinding()
    deployment = _deployment()
    export_config = _export_config()
    binding.update(deployment, export_config)
    context = build_operation_context(
        run_token=2,
        deployment=deployment,
        export_config=export_config,
        session_generation=1,
        operator_object_id="op-1",
    )

    def cancel_soon() -> None:
        time.sleep(0.01)
        context.cancel()

    threading.Thread(target=cancel_soon, daemon=True).start()
    runtime = LiveExportRuntimeAccessor(service)
    outcome = execute_teams_export_run(
        request=request,
        grant=grant,
        binding=binding,
        client_secret="secret",
        local_timezone="UTC",
        context=context,
        runtime=runtime,
        audit_store=None,
        formats_label="csv",
        date_scope_label="Last 7 days",
    )
    assert outcome.result.status in {
        TeamsExportStatus.CANCELLED,
        TeamsExportStatus.FAILED,
        TeamsExportStatus.PARTIAL,
    }


def test_disabled_export_rejected_before_graph() -> None:
    service = _graph_service()
    binding = ExportRuntimeBinding()
    deployment = _deployment()
    disabled = TeamsExportDeploymentConfig(enabled=False, application_client_id=EXPORT_CLIENT)
    binding.update(deployment, disabled)
    request, grant = _authorized_request(Path("/tmp"))
    context = build_operation_context(
        run_token=3,
        deployment=deployment,
        export_config=disabled,
        session_generation=1,
        operator_object_id="op-1",
    )
    with pytest.raises(Exception) as error:
        execute_teams_export_run(
            request=request,
            grant=grant,
            binding=binding,
            client_secret="secret",
            local_timezone="UTC",
            context=context,
            runtime=LiveExportRuntimeAccessor(service),
            audit_store=None,
            formats_label="csv",
            date_scope_label="Last 7 days",
        )
    assert getattr(error.value, "code", "") == "not_authorized"


def test_config_change_during_retrieval_aborts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request, grant = _authorized_request(tmp_path)
    calls = {"n": 0}

    next_url = (
        "https://graph.microsoft.com/v1.0/users/"
        f"{USER_ID}/chats/getAllMessages?$top=50&$skiptoken=page2"
    )

    class _CountingHttp:
        def get(self, url: str, **kwargs: object) -> MagicMock:
            calls["n"] += 1
            if calls["n"] == 1:
                body: dict[str, object] = {"value": [], "@odata.nextLink": next_url}
            else:
                binding.update(
                    _deployment(),
                    TeamsExportDeploymentConfig(
                        enabled=True,
                        application_client_id="88888888-8888-4888-8888-888888888888",
                    ),
                )
                body = {"value": []}
            response = MagicMock()
            response.status_code = 200
            response.headers = {}
            response.json.return_value = body
            return response

        def close(self) -> None:
            pass

    binding = ExportRuntimeBinding()
    deployment = _deployment()
    export_config = _export_config()
    binding.update(deployment, export_config)
    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportGraphClient",
        lambda provider, **kwargs: TeamsExportGraphClient(provider, http=_CountingHttp()),
    )
    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportClientCredentialsProvider",
        lambda **kwargs: type(
            "P",
            (),
            {
                "acquire_token": lambda *a, **k: "tok",
                "clear": lambda *a, **k: None,
                "identity": TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT),
            },
        )(),
    )
    context = build_operation_context(
        run_token=5,
        deployment=deployment,
        export_config=export_config,
        session_generation=1,
        operator_object_id="op-1",
    )
    outcome = execute_teams_export_run(
        request=request,
        grant=grant,
        binding=binding,
        client_secret="secret",
        local_timezone="UTC",
        context=context,
        runtime=LiveExportRuntimeAccessor(_graph_service()),
        audit_store=None,
        formats_label="csv",
        date_scope_label="Last 7 days",
    )
    assert outcome.result.status is TeamsExportStatus.FAILED
    assert outcome.result.message is not None
    assert "configuration changed" in outcome.result.message.casefold()


def test_audit_failure_does_not_fail_completed_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request, grant = _authorized_request(tmp_path)
    http = _PagingHttp([(200, {"value": []}, {})])

    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportGraphClient",
        lambda provider, **kwargs: TeamsExportGraphClient(provider, http=http),
    )
    monkeypatch.setattr(
        "mono365.teams.export.live_run.TeamsExportClientCredentialsProvider",
        lambda **kwargs: type(
            "P",
            (),
            {
                "acquire_token": lambda *a, **k: "tok",
                "clear": lambda *a, **k: None,
                "identity": TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT),
            },
        )(),
    )

    class _BrokenAudit(ActionAuditStore):
        def __init__(self) -> None:
            self.path = tmp_path / "audit.jsonl"

        def append_any(self, *args: object, **kwargs: object) -> None:
            raise OSError("disk full")

    monkeypatch.setattr(
        "mono365.teams.export.live_run.append_teams_export_audit",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )

    service = _graph_service()
    binding = ExportRuntimeBinding()
    deployment = _deployment()
    export_config = _export_config()
    binding.update(deployment, export_config)
    context = build_operation_context(
        run_token=4,
        deployment=deployment,
        export_config=export_config,
        session_generation=1,
        operator_object_id="op-1",
    )
    outcome = execute_teams_export_run(
        request=request,
        grant=grant,
        binding=binding,
        client_secret="secret",
        local_timezone="UTC",
        context=context,
        runtime=LiveExportRuntimeAccessor(service),
        audit_store=ActionAuditStore(tmp_path / "audit.jsonl"),
        formats_label="csv",
        date_scope_label="Last 7 days",
    )
    assert outcome.result.status is TeamsExportStatus.COMPLETE
    assert outcome.audit_error is not None