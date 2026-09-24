"""Coco-compatible Connect-MgGraph one-shot sign-in probe (test mode only)."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import BASELINE_CAPABILITIES, capabilities_for_scopes
from mono365.graph.errors import GraphAuthError
from mono365.graph.models import GraphSession, OperatorIdentity

logger = logging.getLogger(__name__)

LIVE_VALIDATION_REQUIRES_DEPLOYMENT_MESSAGE = (
    "Live target validation requires Mono365 deployment authentication. "
    "PowerShell test sign-in currently validates account connectivity only."
)

GRAPH_AUTH_MODULE_INSTALL_HINT = (
    "Install-Module Microsoft.Graph.Authentication -Scope CurrentUser"
)

SIGN_IN_SCRIPT_TEMPLATE = """\
param(
    [Parameter(Mandatory=$true)]
    [string]$ResultPath
)

$ErrorActionPreference = 'Stop'

Import-Module Microsoft.Graph.Authentication

Connect-MgGraph `
    -Scopes 'User.Read' `
    -ContextScope Process `
    -NoWelcome

try {
    $context = Get-MgContext

    $me = Invoke-MgGraphRequest `
        -Method GET `
        -Uri 'https://graph.microsoft.com/v1.0/me?$select=id,displayName,userPrincipalName,mail'

    $result = @{
        tenant_id = [string]$context.TenantId
        account   = [string]$context.Account
        scopes    = @($context.Scopes)
        user      = $me
    }

    $json = $result | ConvertTo-Json -Depth 5 -Compress

    [System.IO.File]::WriteAllText(
        $ResultPath,
        $json,
        [System.Text.UTF8Encoding]::new($false)
    )
}
finally {
    Disconnect-MgGraph -ErrorAction SilentlyContinue | Out-Null
}
"""

RESULT_FILE_NAME = "result.json"
SCRIPT_FILE_NAME = "signin.ps1"

MODULE_CHECK_SCRIPT = (
    "if (Get-Module Microsoft.Graph.Authentication -ListAvailable) { exit 0 } else { exit 1 }"
)

SubprocessRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


@dataclass(frozen=True, slots=True)
class PowerShellSignInResult:
    tenant_id: str
    account: str
    scopes: tuple[str, ...]
    user: OperatorIdentity


class PowerShellSignInRunner:
    """Run a one-shot Connect-MgGraph probe via pwsh."""

    def __init__(
        self,
        *,
        pwsh_executable: str = "pwsh",
        subprocess_runner: SubprocessRunner | None = None,
    ) -> None:
        self._pwsh = pwsh_executable
        self._subprocess_runner = subprocess_runner or _default_subprocess_runner
        self.last_work_dir: str | None = None

    @property
    def pwsh_executable(self) -> str:
        return self._pwsh

    def pwsh_available(self) -> bool:
        return shutil.which(self._pwsh) is not None

    def graph_authentication_module_available(self) -> bool:
        if not self.pwsh_available():
            return False
        completed = self._subprocess_runner(
            [self._pwsh, "-NoProfile", "-Command", MODULE_CHECK_SCRIPT],
        )
        return completed.returncode == 0

    def prerequisites_error(self) -> str | None:
        if not self.pwsh_available():
            return "PowerShell 7 is required for test sign-in."
        if not self.graph_authentication_module_available():
            return (
                "Microsoft Graph PowerShell Authentication module is required. "
                f"{GRAPH_AUTH_MODULE_INSTALL_HINT}"
            )
        return None

    def sign_in(self) -> PowerShellSignInResult:
        prerequisite = self.prerequisites_error()
        if prerequisite is not None:
            raise GraphAuthError(prerequisite)
        work_dir: str | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="mono365-pwsh-signin-") as temp_dir:
                work_dir = temp_dir
                script_path = Path(temp_dir) / SCRIPT_FILE_NAME
                result_path = Path(temp_dir) / RESULT_FILE_NAME
                script_path.write_text(SIGN_IN_SCRIPT_TEMPLATE, encoding="utf-8")
                completed = self._subprocess_runner(
                    [
                        self._pwsh,
                        "-NoProfile",
                        "-File",
                        str(script_path),
                        "-ResultPath",
                        str(result_path),
                    ]
                )
                if completed.returncode != 0:
                    _log_sign_in_diagnostics(
                        completed.returncode,
                        completed.stdout,
                        completed.stderr,
                        result_path.exists(),
                    )
                    raise GraphAuthError(
                        _failure_message(
                            completed.stdout,
                            completed.stderr,
                            completed.returncode,
                        )
                    )
                try:
                    return _read_sign_in_result_file(result_path)
                except GraphAuthError:
                    _log_sign_in_diagnostics(
                        completed.returncode,
                        completed.stdout,
                        completed.stderr,
                        result_path.exists(),
                    )
                    raise
        finally:
            self.last_work_dir = work_dir


def session_from_sign_in_result(
    result: PowerShellSignInResult,
    *,
    clock: Callable[[], datetime],
) -> GraphSession:
    granted = capabilities_for_scopes(result.scopes) or BASELINE_CAPABILITIES
    return GraphSession(
        tenant_id=result.tenant_id,
        account_name=result.user.display_name,
        username=result.user.user_principal_name or result.account,
        home_account_id=None,
        granted_capabilities=granted,
        connected_at=clock(),
        operator=result.user,
        auth_provider=AuthProvider.POWERSHELL_TEST,
    )


def _default_subprocess_runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        check=False,
    )


def _read_sign_in_result_file(result_path: Path) -> PowerShellSignInResult:
    if not result_path.is_file():
        raise GraphAuthError(
            "PowerShell sign-in completed but no Mono365 result was produced."
        )
    text = result_path.read_text(encoding="utf-8")
    if not text.strip():
        raise GraphAuthError("PowerShell returned an invalid sign-in result.")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise GraphAuthError(
            "PowerShell returned an invalid sign-in result."
        ) from error
    if not isinstance(payload, dict):
        raise GraphAuthError("PowerShell returned an invalid sign-in result.")
    try:
        return _parse_sign_in_payload(payload)
    except ValueError as error:
        raise GraphAuthError(
            "PowerShell returned an invalid sign-in result."
        ) from error


def _log_sign_in_diagnostics(
    returncode: int,
    stdout: str,
    stderr: str,
    result_exists: bool,
) -> None:
    logger.debug(
        "PowerShell sign-in failed returncode=%s stdout_len=%s stderr_len=%s "
        "result_file_exists=%s",
        returncode,
        len(stdout),
        len(stderr),
        result_exists,
    )


def _parse_sign_in_payload(payload: dict[str, Any]) -> PowerShellSignInResult:
    _reject_token_fields(payload)
    tenant_id = _required_text(payload.get("tenant_id"), "tenant_id")
    account = _required_text(payload.get("account"), "account")
    scopes = _scopes(payload.get("scopes"))
    user_payload = payload.get("user")
    if not isinstance(user_payload, dict):
        raise ValueError("user payload is missing")
    _reject_token_fields(user_payload)
    user = _operator(user_payload)
    return PowerShellSignInResult(
        tenant_id=tenant_id,
        account=account,
        scopes=scopes,
        user=user,
    )


def _operator(payload: dict[str, Any]) -> OperatorIdentity:
    object_id = payload.get("id")
    if not isinstance(object_id, str) or not object_id:
        raise ValueError("Graph /me response is missing id")
    return OperatorIdentity(
        object_id=object_id,
        display_name=_optional_text(payload.get("displayName")),
        user_principal_name=_optional_text(payload.get("userPrincipalName")),
        mail=_optional_text(payload.get("mail")),
    )


def _reject_token_fields(payload: dict[str, Any]) -> None:
    forbidden = {
        "accesstoken",
        "access_token",
        "authorization",
        "token",
        "idtoken",
        "id_token",
        "refreshtoken",
        "refresh_token",
    }
    for key in payload:
        normalized = key.replace("-", "").replace("_", "").casefold()
        if normalized in forbidden or "token" in normalized:
            raise ValueError("PowerShell result must not include authentication tokens.")


def _scopes(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list):
        return tuple(str(scope) for scope in value if str(scope).strip())
    return ()


def _required_text(value: object, label: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise ValueError(f"PowerShell result is missing {label}")


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _last_meaningful_line(text: str) -> str | None:
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _failure_message(stdout: str, stderr: str, returncode: int) -> str:
    combined = f"{stdout}\n{stderr}".casefold()
    if "user canceled" in combined or "user cancelled" in combined:
        return "Microsoft sign-in was canceled."
    if "connect-mggraph" in combined and "failed" in combined:
        return "Connect-MgGraph failed. Check PowerShell output in the application log."
    if "/me" in combined and "failed" in combined:
        return "Microsoft Graph /me request failed during test sign-in."
    if returncode < 0:
        return "PowerShell process exited unexpectedly."
    detail = _last_meaningful_line(stderr) or _last_meaningful_line(stdout)
    if detail:
        return detail
    return "PowerShell test sign-in failed."
