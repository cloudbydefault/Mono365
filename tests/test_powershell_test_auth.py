"""PowerShell Connect-MgGraph test sign-in (fully mocked)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from mono365.graph.auth_mode import AuthProvider, GraphAuthMode
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnectionState, GraphSession
from mono365.graph.session import GraphSessionService
from mono365.powershell.test_sign_in import (
    MODULE_CHECK_SCRIPT,
    RESULT_MARKER,
    SIGN_IN_SCRIPT,
    PowerShellSignInRunner,
    _extract_json_payload,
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


def _marked_stdout(*, prefix: str = "", suffix: str = "", **overrides: object) -> str:
    return f"{prefix}{RESULT_MARKER}{_json_result(**overrides)}{suffix}"


class FakeProcess:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _runner(
    *,
    pwsh_available: bool = True,
    module_available: bool = True,
    sign_in_stdout: str | None = None,
    sign_in_returncode: int = 0,
    sign_in_stderr: str = "",
) -> PowerShellSignInRunner:
    calls: list[tuple[list[str], str]] = []

    def subprocess_runner(command: list[str], stdin: str) -> FakeProcess:
        calls.append((command, stdin))
        if command and MODULE_CHECK_SCRIPT in command[-1]:
            return FakeProcess(0 if module_available else 1)
        stdout = sign_in_stdout if sign_in_stdout is not None else _marked_stdout()
        return FakeProcess(
            sign_in_returncode,
            stdout=stdout,
            stderr=sign_in_stderr,
        )

    runner = PowerShellSignInRunner(
        pwsh_executable="pwsh",
        subprocess_runner=subprocess_runner,
    )
    if not pwsh_available:
        runner.pwsh_available = lambda: False  # type: ignore[method-assign]
    runner._calls = calls  # type: ignore[attr-defined]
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


def test_sign_in_script_emits_result_marker() -> None:
    assert RESULT_MARKER in SIGN_IN_SCRIPT
    assert f"'{RESULT_MARKER}'" in SIGN_IN_SCRIPT or RESULT_MARKER in SIGN_IN_SCRIPT


def test_extract_json_payload_marker_only() -> None:
    payload = _extract_json_payload(_marked_stdout())
    assert payload["tenant_id"] == TENANT


def test_extract_json_payload_text_before_marker() -> None:
    payload = _extract_json_payload(
        _marked_stdout(prefix="Loading modules...\nWelcome to pwsh\n")
    )
    assert payload["account"] == "admin@example.test"


def test_extract_json_payload_ansi_before_marker() -> None:
    payload = _extract_json_payload(
        _marked_stdout(prefix="\x1b[?1h\x1b[?1l")
    )
    assert payload["user"]["id"] == "operator-1"


def test_extract_json_payload_trailing_noise_after_json() -> None:
    payload = _extract_json_payload(
        _marked_stdout(suffix="\x1b[0m\r\nDisconnected.\n")
    )
    assert payload["tenant_id"] == TENANT


def test_extract_json_payload_ignores_unmarked_json_before_marker() -> None:
    stdout = (
        '{"noise":"decoy"}\n'
        f"{RESULT_MARKER}{_json_result()}"
    )
    payload = _extract_json_payload(stdout)
    assert payload["tenant_id"] == TENANT


def test_extract_json_payload_rejects_missing_marker() -> None:
    import pytest

    with pytest.raises(ValueError, match="marker"):
        _extract_json_payload(_json_result())


def test_extract_json_payload_rejects_malformed_json_after_marker() -> None:
    import pytest

    with pytest.raises(json.JSONDecodeError):
        _extract_json_payload(f"{RESULT_MARKER}{{'tenant_id':")


def test_sign_in_script_uses_connect_mggraph_without_client_or_tenant() -> None:
    lowered = SIGN_IN_SCRIPT.casefold()
    connect_line = next(
        line for line in lowered.splitlines() if "connect-mggraph" in line
    )
    assert "user.read" in connect_line
    assert "-contextscope process" in connect_line
    assert "clientid" not in connect_line.replace("-", "").replace("_", "")
    assert "tenantid" not in connect_line.replace("-", "").replace("_", "")
    assert "usedeviceauthentication" not in connect_line.replace("-", "").replace(
        "_", ""
    )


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
    assert "access_token" not in _json_result().casefold()


def test_token_fields_in_json_are_rejected() -> None:
    runner = _runner(sign_in_stdout=_marked_stdout(access_token="secret"))
    service = GraphSessionService(None, powershell_runner=runner)
    connection = service.connect()
    assert connection.state is GraphConnectionState.ERROR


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
    service.resolutions.put(
        _verified_resolution(target),
    )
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


def test_runner_invokes_pwsh_with_script_on_stdin() -> None:
    runner = _runner()
    runner.sign_in()
    command, stdin = runner._calls[-1]  # type: ignore[attr-defined]
    assert command[:2] == ["pwsh", "-NoProfile"]
    assert SIGN_IN_SCRIPT.strip() in stdin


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
