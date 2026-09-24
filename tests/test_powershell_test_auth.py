"""PowerShell Connect-MgGraph test sign-in (fully mocked)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from mono365.graph.auth_mode import AuthProvider, GraphAuthMode
from mono365.graph.errors import GraphAuthError
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnectionState, GraphSession
from mono365.graph.session import GraphSessionService
from mono365.powershell.test_sign_in import (
    MODULE_CHECK_SCRIPT,
    RESULT_FILE_NAME,
    SCRIPT_FILE_NAME,
    SIGN_IN_SCRIPT_TEMPLATE,
    PowerShellSignInRunner,
    _read_sign_in_result_file,
    session_from_sign_in_result,
)
from mono365.targets.models import TargetIdentity, TargetType
from mono365.ui.graph_state import GraphStateController


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
NOW = datetime(2026, 9, 24, 12, 0)


def _json_result(**overrides: object) -> str:
    payload = {
        "tenant_id": TENANT,
        "account": "admin@example.test",
        "scopes": ["User.Read"],
        "user": {
            "id": "operator-1",
            "displayName": "Example Admin",
            "userPrincipalName": "admin@example.test",
            "mail": "admin@example.test",
        },
    }
    payload.update(overrides)
    return json.dumps(payload, separators=(",", ":"))


class FakeProcess:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _runner(
    *,
    pwsh_available: bool = True,
    module_available: bool = True,
    result_json: str | None = "_default",
    write_result_file: bool = True,
    sign_in_returncode: int = 0,
    sign_in_stderr: str = "",
) -> PowerShellSignInRunner:
    calls: list[list[str]] = []
    scripts_written: list[str] = []

    def subprocess_runner(command: list[str]) -> FakeProcess:
        calls.append(command)
        if command and MODULE_CHECK_SCRIPT in command[-1]:
            return FakeProcess(0 if module_available else 1)
        if "-File" in command:
            file_index = command.index("-File")
            script_path = Path(command[file_index + 1])
            scripts_written.append(script_path.read_text(encoding="utf-8"))
            result_index = command.index("-ResultPath")
            result_path = Path(command[result_index + 1])
            if write_result_file and result_json is not None:
                body = _json_result() if result_json == "_default" else result_json
                if body is not None:
                    result_path.write_text(body, encoding="utf-8")
            return FakeProcess(
                sign_in_returncode,
                stderr=sign_in_stderr,
            )
        return FakeProcess(1)

    runner = PowerShellSignInRunner(
        pwsh_executable="pwsh",
        subprocess_runner=subprocess_runner,
    )
    if not pwsh_available:
        runner.pwsh_available = lambda: False  # type: ignore[method-assign]
    runner._calls = calls  # type: ignore[attr-defined]
    runner._scripts_written = scripts_written  # type: ignore[attr-defined]
    return runner


def test_no_deployment_selects_powershell_test_mode() -> None:
    service = GraphSessionService(None, powershell_runner=_runner())
    assert service.auth_mode is GraphAuthMode.POWERSHELL_TEST
    assert service.connection.auth_mode is GraphAuthMode.POWERSHELL_TEST


def test_pwsh_missing_shows_requirement_message() -> None:
    service = GraphSessionService(None, powershell_runner=_runner(pwsh_available=False))
    connection = service.connect()
    assert connection.state is GraphConnectionState.ERROR
    assert connection.safe_message == "PowerShell 7 is required for test sign-in."


def test_graph_authentication_module_missing_shows_install_hint() -> None:
    service = GraphSessionService(
        None,
        powershell_runner=_runner(module_available=False),
    )
    connection = service.connect()
    assert connection.state is GraphConnectionState.ERROR
    assert "Microsoft Graph PowerShell Authentication module is required." in (
        connection.safe_message or ""
    )
    assert "Install-Module Microsoft.Graph.Authentication" in connection.safe_message or ""


def test_sign_in_invokes_pwsh_file_not_stdin_command() -> None:
    runner = _runner()
    runner.sign_in()
    command = runner._calls[-1]  # type: ignore[attr-defined]
    assert command[:3] == ["pwsh", "-NoProfile", "-File"]
    assert "-Command" not in command
    assert command[-2] == "-ResultPath"
    assert command[-1].endswith(RESULT_FILE_NAME)


def test_sign_in_script_content() -> None:
    runner = _runner()
    runner.sign_in()
    script = runner._scripts_written[0]  # type: ignore[attr-defined]
    lowered = script.casefold()
    connect_region = lowered[
        lowered.index("connect-mggraph") : lowered.index("get-mgcontext")
    ]
    assert "user.read" in connect_region
    assert "-contextscope" in connect_region.replace(" ", "")
    assert "process" in connect_region
    assert "clientid" not in connect_region.replace("-", "").replace("_", "")
    assert "tenantid" not in connect_region.replace("-", "").replace("_", "")
    assert "usedeviceauthentication" not in connect_region.replace("-", "").replace(
        "_", ""
    )
    assert SIGN_IN_SCRIPT_TEMPLATE.strip() in script


def test_read_sign_in_result_file_parses_utf8_json(tmp_path: Path) -> None:
    result_path = tmp_path / RESULT_FILE_NAME
    result_path.write_text(_json_result(), encoding="utf-8")
    parsed = _read_sign_in_result_file(result_path)
    assert parsed.tenant_id == TENANT
    assert parsed.user.user_principal_name == "admin@example.test"


def test_missing_result_file_error() -> None:
    runner = _runner(write_result_file=False)
    service = GraphSessionService(None, powershell_runner=runner)
    connection = service.connect()
    assert connection.state is GraphConnectionState.ERROR
    assert "no mono365 result was produced" in (connection.safe_message or "").casefold()


def test_empty_result_file_rejected(tmp_path: Path) -> None:
    result_path = tmp_path / RESULT_FILE_NAME
    result_path.write_text("   ", encoding="utf-8")
    with pytest.raises(GraphAuthError, match="invalid sign-in result"):
        _read_sign_in_result_file(result_path)


def test_malformed_json_rejected(tmp_path: Path) -> None:
    result_path = tmp_path / RESULT_FILE_NAME
    result_path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(GraphAuthError, match="invalid sign-in result"):
        _read_sign_in_result_file(result_path)


def test_missing_tenant_rejected(tmp_path: Path) -> None:
    result_path = tmp_path / RESULT_FILE_NAME
    result_path.write_text(
        json.dumps({"account": "a@b.test", "user": {"id": "1"}}),
        encoding="utf-8",
    )
    with pytest.raises(GraphAuthError, match="invalid sign-in result"):
        _read_sign_in_result_file(result_path)


def test_token_field_rejected(tmp_path: Path) -> None:
    result_path = tmp_path / RESULT_FILE_NAME
    result_path.write_text(_json_result(access_token="secret"), encoding="utf-8")
    with pytest.raises(GraphAuthError, match="invalid sign-in result"):
        _read_sign_in_result_file(result_path)


def test_successful_sign_in_parses_context_and_me() -> None:
    runner = _runner()
    service = GraphSessionService(None, powershell_runner=runner, clock=lambda: NOW)
    connection = service.connect()
    assert connection.state is GraphConnectionState.CONNECTED
    session = connection.session
    assert session is not None
    assert session.tenant_id == TENANT
    assert session.username == "admin@example.test"
    assert session.auth_provider is AuthProvider.POWERSHELL_TEST
    assert session.operator is not None
    assert session.operator.user_principal_name == "admin@example.test"


def test_nonzero_powershell_exit_is_safe_error() -> None:
    runner = _runner(sign_in_returncode=1, sign_in_stderr="Connect-MgGraph failed")
    service = GraphSessionService(None, powershell_runner=runner)
    connection = service.connect()
    assert connection.state is GraphConnectionState.ERROR
    assert connection.safe_message


def test_temp_directory_removed_after_success() -> None:
    runner = _runner()
    runner.sign_in()
    assert runner.last_work_dir is not None
    assert not Path(runner.last_work_dir).exists()
    assert not (Path(runner.last_work_dir) / SCRIPT_FILE_NAME).exists()


def test_temp_directory_removed_after_failure() -> None:
    runner = _runner(sign_in_returncode=1)
    service = GraphSessionService(None, powershell_runner=runner)
    service.connect()
    assert runner.last_work_dir is not None
    assert not Path(runner.last_work_dir).exists()


def test_powershell_test_session_not_production_eligible() -> None:
    session = GraphSession(
        TENANT,
        None,
        "admin@example.test",
        None,
        frozenset({GraphCapability.SIGN_IN}),
        NOW,
        auth_provider=AuthProvider.POWERSHELL_TEST,
    )
    assert not session.allows_production_actions


def test_validate_live_reports_clear_unsupported_message(qapp) -> None:
    runner = _runner()
    service = GraphSessionService(None, powershell_runner=runner)
    service.connect()
    controller = GraphStateController(service)
    messages: list[str] = []
    controller.operation_failed.connect(
        lambda operation, message: messages.append(f"{operation}:{message}")
    )
    controller.validate_targets(
        (
            TargetIdentity(
                TargetType.USER,
                "user-1",
                "User",
                "user@example.test",
                "Entra_Users_Properties",
                Path("/reports/users.csv"),
                NOW,
            ),
        )
    )
    assert messages
    assert "deployment authentication" in messages[0].casefold()


def test_sign_out_clears_test_identity_preserves_external_targets() -> None:
    runner = _runner()
    service = GraphSessionService(None, powershell_runner=runner)
    service.connect()
    target = TargetIdentity(
        TargetType.USER,
        "user-1",
        "User",
        "user@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
    )
    service.resolutions.put(_verified_resolution(target))
    connection = service.sign_out()
    assert connection.state is GraphConnectionState.DISCONNECTED
    assert service.session is None
    assert service.resolver is None


def test_deployment_still_uses_msal_path() -> None:
    from mono365.graph.models import GraphConfiguration
    from tests.test_graph_session import FakeApp, Http, _result

    app = FakeApp(_result())
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )
    connection = service.connect()
    assert connection.session is not None
    assert connection.session.auth_provider is AuthProvider.DEPLOYMENT
    assert connection.auth_mode is GraphAuthMode.DEPLOYMENT
    assert service.resolver is not None


def test_session_from_sign_in_result_never_exposes_token_text() -> None:
    from mono365.graph.models import OperatorIdentity
    from mono365.powershell.test_sign_in import PowerShellSignInResult

    result = PowerShellSignInResult(
        tenant_id=TENANT,
        account="admin@example.test",
        scopes=("User.Read",),
        user=OperatorIdentity("operator-1", "Admin", "admin@example.test", None),
    )
    session = session_from_sign_in_result(result, clock=lambda: NOW)
    assert "token" not in repr(session).casefold()


def _verified_resolution(target: TargetIdentity):
    from mono365.graph.models import LiveTargetResolution, ResolutionStatus

    return LiveTargetResolution(
        target=target,
        status=ResolutionStatus.VERIFIED,
        tenant_id=TENANT,
        resolved_at=NOW,
    )
