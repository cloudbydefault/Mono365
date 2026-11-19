"""One-shot Microsoft Graph PowerShell bootstrap for the Deployment Assistant."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from mono365.deployment.errors import DeploymentError
from mono365.deployment.models import (
    AppRoleAssignment,
    BootstrapInspectPayload,
    BootstrapWritePayload,
    GraphAppRoleMapping,
    GraphScopeMapping,
    InspectedApplication,
    InspectedServicePrincipal,
    PermissionGrant,
    ResourceAccessEntry,
    ResourceAccessItem,
)
from mono365.core.resources import deployment_bootstrap_script
from mono365.deployment.permission_catalog import bootstrap_scopes_for_operation
from mono365.deployment.sanitization import (
    INSUFFICIENT_PRIVILEGE_MESSAGE,
    payload_contains_token_fields,
    sanitize_deployment_error,
)

logger = logging.getLogger(__name__)

SCRIPT_FILE_NAME = "bootstrap.ps1"
REQUEST_FILE_NAME = "request.json"
RESULT_FILE_NAME = "result.json"


def bootstrap_script_path() -> Path:
    return deployment_bootstrap_script()


BOOTSTRAP_SCRIPT_PATH = bootstrap_script_path()
GRAPH_AUTH_MODULE_INSTALL_HINT = (
    "Install-Module Microsoft.Graph.Authentication -Scope CurrentUser"
)
MODULE_CHECK_SCRIPT = (
    "if (Get-Module Microsoft.Graph.Authentication -ListAvailable) { exit 0 } else { exit 1 }"
)
DEFAULT_TIMEOUT_S = 600.0

SubprocessRunner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True, slots=True)
class BootstrapRequest:
    operation: str
    expected_tenant_id: str
    client_id: str
    extra: Mapping[str, Any] | None = None

    def to_mapping(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "operation": self.operation,
            "expected_tenant_id": self.expected_tenant_id,
            "client_id": self.client_id,
        }
        if self.extra:
            payload.update(dict(self.extra))
        payload["bootstrap_scopes"] = list(
            bootstrap_scopes_for_operation(
                self.operation,
                create_service_principal=bool(payload.get("create_service_principal")),
            )
        )
        return payload


class DeploymentBootstrapRunner:
    """Run a packaged one-shot Connect-MgGraph bootstrap process."""

    def __init__(
        self,
        *,
        pwsh_executable: str = "pwsh",
        subprocess_runner: SubprocessRunner | None = None,
        script_path: Path | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._pwsh = pwsh_executable
        self._subprocess_runner = subprocess_runner or _default_subprocess_runner
        self._script_path = script_path or bootstrap_script_path()
        self._timeout_s = timeout_s
        self.last_work_dir: str | None = None
        self.last_command: list[str] | None = None

    @property
    def pwsh_executable(self) -> str:
        return self._pwsh

    @property
    def script_path(self) -> Path:
        return self._script_path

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
            return "PowerShell 7 is required for the Deployment Assistant."
        if not self.graph_authentication_module_available():
            return (
                "Microsoft Graph PowerShell Authentication module is required. "
                f"{GRAPH_AUTH_MODULE_INSTALL_HINT}"
            )
        if not self._script_path.is_file():
            return "Deployment Assistant bootstrap script is missing."
        return None

    def inspect(
        self,
        *,
        expected_tenant_id: str,
        client_id: str,
    ) -> BootstrapInspectPayload:
        payload = self._run(
            BootstrapRequest(
                operation="inspect",
                expected_tenant_id=expected_tenant_id,
                client_id=client_id,
            )
        )
        return parse_inspect_payload(payload)

    def configure_permissions(
        self,
        *,
        expected_tenant_id: str,
        client_id: str,
        application_object_id: str,
        required_resource_access: Sequence[Mapping[str, Any]],
        public_client_redirect_uris: Sequence[str] | None,
        is_fallback_public_client: bool | None,
    ) -> BootstrapWritePayload:
        extra: dict[str, Any] = {
            "application_object_id": application_object_id,
            "required_resource_access": list(required_resource_access),
            "public_client_redirect_uris": (
                list(public_client_redirect_uris)
                if public_client_redirect_uris is not None
                else None
            ),
            "is_fallback_public_client": is_fallback_public_client,
        }
        payload = self._run(
            BootstrapRequest(
                operation="configure_permissions",
                expected_tenant_id=expected_tenant_id,
                client_id=client_id,
                extra=extra,
            )
        )
        return parse_write_payload(payload)

    def grant_consent(
        self,
        *,
        expected_tenant_id: str,
        client_id: str,
        graph_service_principal_id: str,
        scope: str,
        existing_grant_id: str | None,
        create_service_principal: bool = False,
    ) -> BootstrapWritePayload:
        payload = self._run(
            BootstrapRequest(
                operation="grant_consent",
                expected_tenant_id=expected_tenant_id,
                client_id=client_id,
                extra={
                    "graph_service_principal_id": graph_service_principal_id,
                    "scope": scope,
                    "existing_grant_id": existing_grant_id,
                    "create_service_principal": create_service_principal,
                },
            )
        )
        return parse_write_payload(payload)

    def grant_app_role(
        self,
        *,
        expected_tenant_id: str,
        client_id: str,
        graph_service_principal_id: str,
        app_role_id: str,
        create_service_principal: bool = False,
    ) -> BootstrapWritePayload:
        payload = self._run(
            BootstrapRequest(
                operation="grant_app_role",
                expected_tenant_id=expected_tenant_id,
                client_id=client_id,
                extra={
                    "graph_service_principal_id": graph_service_principal_id,
                    "app_role_id": app_role_id,
                    "create_service_principal": create_service_principal,
                },
            )
        )
        return parse_write_payload(payload)

    def _run(self, request: BootstrapRequest) -> dict[str, Any]:
        prerequisite = self.prerequisites_error()
        if prerequisite is not None:
            raise DeploymentError(prerequisite)
        work_dir: str | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="mono365-deploy-") as temp_dir:
                work_dir = temp_dir
                request_path = Path(temp_dir) / REQUEST_FILE_NAME
                result_path = Path(temp_dir) / RESULT_FILE_NAME
                request_path.write_text(
                    json.dumps(request.to_mapping(), indent=2) + "\n",
                    encoding="utf-8",
                )
                command = [
                    self._pwsh,
                    "-NoLogo",
                    "-NoProfile",
                    "-File",
                    str(self._script_path),
                    "-RequestPath",
                    str(request_path),
                    "-ResultPath",
                    str(result_path),
                ]
                self.last_command = command
                try:
                    completed = self._subprocess_runner(
                        command,
                        timeout=self._timeout_s,
                    )
                except TypeError:
                    completed = self._subprocess_runner(command)
                except subprocess.TimeoutExpired as error:
                    _kill_timed_out(error)
                    raise DeploymentError(
                        "Deployment Assistant timed out waiting for Microsoft Graph."
                    ) from error
                payload = _read_result_file(result_path)
                if completed.returncode != 0 and not payload:
                    _log_bootstrap_diagnostics(
                        completed.returncode,
                        completed.stdout,
                        completed.stderr,
                        result_path.exists(),
                    )
                    raise DeploymentError(
                        _failure_message(
                            completed.stdout,
                            completed.stderr,
                            completed.returncode,
                        )
                    )
                if not payload:
                    raise DeploymentError(
                        "Deployment Assistant completed but no Mono365 result was produced."
                    )
                _reject_token_fields(payload)
                error_code = payload.get("error_code")
                http_status = payload.get("http_status")
                if error_code == "forbidden" or http_status == 403:
                    logger.debug(
                        "Deployment Assistant Graph 403 after sanitization: %s",
                        sanitize_deployment_error(str(payload.get("error_message") or "")),
                    )
                    raise DeploymentError(INSUFFICIENT_PRIVILEGE_MESSAGE)
                if payload.get("ok") is not True:
                    raise DeploymentError(
                        _failure_message(
                            completed.stdout,
                            completed.stderr,
                            completed.returncode,
                            payload_message=payload.get("error_message"),
                        )
                    )
                if payload.get("disconnected") is not True:
                    raise DeploymentError(
                        "Deployment Assistant bootstrap session was not disconnected."
                    )
                return payload
        finally:
            self.last_work_dir = work_dir


def bootstrap_script_text() -> str:
    return bootstrap_script_path().read_text(encoding="utf-8")


def bootstrap_script_uses_process_scoped_connect() -> bool:
    text = bootstrap_script_text()
    return (
        "Connect-MgGraph" in text
        and "ContextScope Process" in text
        and "Disconnect-MgGraph" in text
        and "bootstrap_scopes" in text
        and "-Scopes $bootstrapScopes" in text
    )


def parse_inspect_payload(payload: dict[str, Any]) -> BootstrapInspectPayload:
    _reject_token_fields(payload)
    return BootstrapInspectPayload(
        disconnected=bool(payload.get("disconnected")),
        authenticated_tenant_id=_required_guid(
            payload.get("authenticated_tenant_id"), "authenticated_tenant_id"
        ),
        account=_optional_text(payload.get("account")),
        application=_parse_application(payload.get("application")),
        graph_service_principal=_parse_service_principal(
            payload.get("graph_service_principal")
        ),
        graph_scope_catalog=_parse_catalog(payload.get("graph_scope_catalog")),
        graph_app_role_catalog=_parse_app_role_catalog(
            payload.get("graph_app_role_catalog")
        ),
        service_principal=_parse_service_principal(payload.get("service_principal")),
        permission_grants=_parse_grants(payload.get("permission_grants")),
        app_role_assignments=_parse_app_role_assignments(
            payload.get("app_role_assignments")
        ),
        http_status=_optional_int(payload.get("http_status")),
        error_code=_optional_text(payload.get("error_code")),
        error_message=_optional_text(payload.get("error_message")),
        blocked=bool(payload.get("blocked")),
        block_reason=_optional_text(payload.get("block_reason")),
    )


def parse_write_payload(payload: dict[str, Any]) -> BootstrapWritePayload:
    _reject_token_fields(payload)
    return BootstrapWritePayload(
        disconnected=bool(payload.get("disconnected")),
        authenticated_tenant_id=_required_guid(
            payload.get("authenticated_tenant_id"), "authenticated_tenant_id"
        ),
        write_acknowledged=bool(payload.get("write_acknowledged")),
        application=_parse_application(payload.get("application")),
        service_principal=_parse_service_principal(payload.get("service_principal")),
        created_service_principal=bool(payload.get("created_service_principal")),
        permission_grants=_parse_grants(payload.get("permission_grants")),
        app_role_assignments=_parse_app_role_assignments(
            payload.get("app_role_assignments")
        ),
        http_status=_optional_int(payload.get("http_status")),
        error_code=_optional_text(payload.get("error_code")),
        error_message=_optional_text(payload.get("error_message")),
        blocked=bool(payload.get("blocked")),
        block_reason=_optional_text(payload.get("block_reason")),
    )


def serialize_resource_access(
    entries: Sequence[ResourceAccessEntry],
) -> list[dict[str, Any]]:
    return [
        {
            "resourceAppId": entry.resource_app_id,
            "resourceAccess": [
                {"id": item.id, "type": item.type} for item in entry.resource_access
            ],
        }
        for entry in entries
    ]


def _default_subprocess_runner(
    command: Sequence[str],
    **kwargs: Any,
) -> subprocess.CompletedProcess[str]:
    timeout = kwargs.get("timeout")
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _kill_timed_out(error: subprocess.TimeoutExpired) -> None:
    process = getattr(error, "process", None)
    if process is not None and process.poll() is None:
        process.kill()
        process.wait(timeout=3)


def _read_result_file(result_path: Path) -> dict[str, Any]:
    if not result_path.is_file():
        return {}
    text = result_path.read_text(encoding="utf-8")
    if not text.strip():
        raise DeploymentError("Deployment Assistant returned an empty result.")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise DeploymentError(
            "Deployment Assistant returned an invalid result."
        ) from error
    if not isinstance(payload, dict):
        raise DeploymentError("Deployment Assistant returned an invalid result.")
    _reject_token_fields(payload)
    return payload


def _reject_token_fields(payload: dict[str, Any]) -> None:
    if payload_contains_token_fields(payload):
        raise DeploymentError(
            "Deployment Assistant result must not include authentication tokens."
        )


def _parse_application(value: object) -> InspectedApplication | None:
    if not isinstance(value, dict) or not value:
        return None
    _reject_token_fields(value)
    object_id = _required_text(value.get("object_id") or value.get("id"), "application id")
    app_id = _required_text(value.get("app_id") or value.get("appId"), "application appId")
    uris = value.get("public_client_redirect_uris") or value.get("redirectUris") or []
    entries_raw = value.get("required_resource_access") or value.get(
        "requiredResourceAccess"
    ) or []
    fallback = value.get("is_fallback_public_client")
    if fallback is None:
        fallback = value.get("isFallbackPublicClient")
    return InspectedApplication(
        object_id=object_id,
        app_id=app_id,
        display_name=_optional_text(value.get("display_name") or value.get("displayName")),
        required_resource_access=_parse_resource_access(entries_raw),
        public_client_redirect_uris=_string_tuple(uris),
        is_fallback_public_client=bool(fallback) if fallback is not None else None,
        sign_in_audience=_optional_text(
            value.get("sign_in_audience") or value.get("signInAudience")
        ),
    )


def _parse_resource_access(value: object) -> tuple[ResourceAccessEntry, ...]:
    if not isinstance(value, list):
        return ()
    entries: list[ResourceAccessEntry] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        app_id = item.get("resourceAppId") or item.get("resource_app_id")
        if not isinstance(app_id, str) or not app_id:
            continue
        access_raw = item.get("resourceAccess") or item.get("resource_access") or []
        access: list[ResourceAccessItem] = []
        if isinstance(access_raw, list):
            for entry in access_raw:
                if not isinstance(entry, dict):
                    continue
                access_id = entry.get("id")
                access_type = entry.get("type")
                if isinstance(access_id, str) and isinstance(access_type, str):
                    access.append(ResourceAccessItem(id=access_id, type=access_type))
        entries.append(
            ResourceAccessEntry(resource_app_id=app_id, resource_access=tuple(access))
        )
    return tuple(entries)


def _parse_service_principal(value: object) -> InspectedServicePrincipal | None:
    if not isinstance(value, dict) or not value:
        return None
    object_id = value.get("object_id") or value.get("id")
    app_id = value.get("app_id") or value.get("appId")
    if not isinstance(object_id, str) or not object_id:
        return None
    if not isinstance(app_id, str) or not app_id:
        return None
    return InspectedServicePrincipal(
        object_id=object_id,
        app_id=app_id,
        display_name=_optional_text(value.get("display_name") or value.get("displayName")),
    )


def _parse_catalog(value: object) -> tuple[GraphScopeMapping, ...]:
    if not isinstance(value, list):
        return ()
    items: list[GraphScopeMapping] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        scope_id = entry.get("id")
        scope_value = entry.get("value")
        if isinstance(scope_id, str) and isinstance(scope_value, str) and scope_value:
            items.append(GraphScopeMapping(id=scope_id, value=scope_value))
    return tuple(items)


def _parse_app_role_catalog(value: object) -> tuple[GraphAppRoleMapping, ...]:
    if not isinstance(value, list):
        return ()
    items: list[GraphAppRoleMapping] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        role_id = entry.get("id")
        role_value = entry.get("value")
        if isinstance(role_id, str) and isinstance(role_value, str) and role_value:
            items.append(GraphAppRoleMapping(id=role_id, value=role_value))
    return tuple(items)


def _parse_app_role_assignments(value: object) -> tuple[AppRoleAssignment, ...]:
    if not isinstance(value, list):
        return ()
    assignments: list[AppRoleAssignment] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        assignments.append(
            AppRoleAssignment(
                object_id=_required_text(
                    entry.get("object_id") or entry.get("id"), "assignment id"
                ),
                principal_id=_required_text(
                    entry.get("principal_id") or entry.get("principalId"),
                    "assignment principalId",
                ),
                resource_id=_required_text(
                    entry.get("resource_id") or entry.get("resourceId"),
                    "assignment resourceId",
                ),
                app_role_id=_required_text(
                    entry.get("app_role_id") or entry.get("appRoleId"),
                    "assignment appRoleId",
                ),
            )
        )
    return tuple(assignments)


def _parse_grants(value: object) -> tuple[PermissionGrant, ...]:
    if not isinstance(value, list):
        return ()
    grants: list[PermissionGrant] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        grants.append(
            PermissionGrant(
                object_id=_required_text(entry.get("object_id") or entry.get("id"), "grant id"),
                client_id=_required_text(
                    entry.get("client_id") or entry.get("clientId"), "grant clientId"
                ),
                resource_id=_required_text(
                    entry.get("resource_id") or entry.get("resourceId"),
                    "grant resourceId",
                ),
                consent_type=_required_text(
                    entry.get("consent_type") or entry.get("consentType"),
                    "grant consentType",
                ),
                scope=str(entry.get("scope") or ""),
            )
        )
    return tuple(grants)


def _log_bootstrap_diagnostics(
    returncode: int,
    stdout: str,
    stderr: str,
    result_exists: bool,
) -> None:
    logger.debug(
        "Deployment bootstrap failed returncode=%s stdout_len=%s stderr_len=%s "
        "result_file_exists=%s",
        returncode,
        len(stdout or ""),
        len(stderr or ""),
        result_exists,
    )


def _failure_message(
    stdout: str,
    stderr: str,
    returncode: int,
    payload_message: object = None,
) -> str:
    combined = f"{stdout}\n{stderr}".casefold()
    if "user canceled" in combined or "user cancelled" in combined:
        return "Microsoft sign-in was canceled."
    if "connect-mggraph" in combined and "failed" in combined:
        return "Connect-MgGraph failed. Check PowerShell output in the application log."
    if returncode < 0:
        return "PowerShell process exited unexpectedly."
    if isinstance(payload_message, str) and payload_message.strip():
        return sanitize_deployment_error(payload_message)
    detail = _last_meaningful_line(stderr) or _last_meaningful_line(stdout)
    if detail:
        return sanitize_deployment_error(detail)
    return "Deployment Assistant operation failed."


def _last_meaningful_line(text: str) -> str | None:
    for line in reversed((text or "").splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _required_text(value: object, label: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise DeploymentError(f"Deployment Assistant result is missing {label}.")


def _required_guid(value: object, label: str) -> str:
    text = _required_text(value, label)
    try:
        return str(UUID(text))
    except ValueError as error:
        raise DeploymentError(f"Deployment Assistant returned an invalid {label}.") from error


def _optional_text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _optional_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    return None


def _string_tuple(value: object) -> tuple[str, ...]:
    if isinstance(value, str) and value.strip():
        return (value.strip(),)
    if isinstance(value, list):
        return tuple(str(item) for item in value if str(item).strip())
    return ()
