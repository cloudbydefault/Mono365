"""Explicit Microsoft Graph mutation boundary (bounded POST/PATCH/DELETE)."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import requests

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GRAPH_BASE_URL, _error_details, _safe_log_path
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphErrorDetails,
    GraphNetworkError,
    GraphPermissionError,
    GraphRequestError,
)


_MEMBER_REF_PATTERN = re.compile(
    r"^/groups/[^/]+/members/[^/]+/\$ref$",
    re.IGNORECASE,
)
_GROUP_MEMBER_ADD_REF_PATTERN = re.compile(
    r"^/groups/[^/]+/members/\$ref$",
    re.IGNORECASE,
)
_ROLE_ASSIGNABLE_MEMBER_REF_CAPABILITIES = frozenset(
    {
        GraphCapability.GROUP_MEMBERS_READWRITE,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
    }
)
_MANAGER_REF_PATTERN = re.compile(
    r"^/users/[^/]+/manager/\$ref$",
    re.IGNORECASE,
)
_APP_ROLE_ASSIGNMENT_PATTERN = re.compile(
    r"^/users/[^/]+/appRoleAssignments/[^/]+$",
    re.IGNORECASE,
)
_DIRECTORY_ROLE_ASSIGNMENT_PATTERN = re.compile(
    r"^/roleManagement/directory/roleAssignments/[^/]+$",
    re.IGNORECASE,
)
_AUTOPILOT_UNASSIGN_PATTERN = re.compile(
    r"^/deviceManagement/windowsAutopilotDeviceIdentities/[^/]+/unassignUserFromDevice$",
    re.IGNORECASE,
)
_AUTOPILOT_DELETE_PATTERN = re.compile(
    r"^/deviceManagement/windowsAutopilotDeviceIdentities/[^/]+$",
    re.IGNORECASE,
)
_MANAGED_DEVICE_DELETE_PATTERN = re.compile(
    r"^/deviceManagement/managedDevices/[^/]+$",
    re.IGNORECASE,
)
_USER_DELETE_PATTERN = re.compile(
    r"^/users/[^/]+$",
    re.IGNORECASE,
)
_TAP_METHOD_DELETE_PATTERN = re.compile(
    r"^/users/[^/]+/authentication/temporaryAccessPassMethods/[^/]+$",
    re.IGNORECASE,
)


class HttpMutationSession(Protocol):
    def post(self, url: str, **kwargs: Any) -> Any: ...
    def patch(self, url: str, **kwargs: Any) -> Any: ...
    def delete(self, url: str, **kwargs: Any) -> Any: ...


class GraphMutationClient:
    """Bounded mutation client; no GET and no blind mutation retries."""

    def __init__(
        self,
        auth: GraphTokenProvider,
        *,
        http: HttpMutationSession | None = None,
        timeout: tuple[float, float] = (5.0, 30.0),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._auth = auth
        self._http = http or requests.Session()
        self._timeout = timeout
        self._sleep = sleep
        self._logger = logging.getLogger(__name__)

    def post(
        self,
        path: str,
        *,
        capability: GraphCapability,
        json_body: Mapping[str, object] | None = None,
    ) -> GraphMutationResult:
        return self._request(
            "POST",
            path,
            capability=capability,
            json_body=json_body,
        )

    def patch(
        self,
        path: str,
        *,
        capability: GraphCapability,
        json_body: Mapping[str, object],
    ) -> GraphMutationResult:
        return self._request(
            "PATCH",
            path,
            capability=capability,
            json_body=json_body,
        )

    def add_group_member_reference(
        self,
        group_id: str,
        member_object_id: str,
    ) -> GraphMutationResult:
        group = group_id.strip()
        member = member_object_id.strip()
        if not group or not member:
            raise ValueError("Group and member object IDs are required.")
        if "/" in group or "/" in member:
            raise ValueError("Only group membership add references are permitted.")
        from urllib.parse import quote

        path = f"/groups/{quote(group, safe='')}/members/$ref"
        if _GROUP_MEMBER_ADD_REF_PATTERN.fullmatch(path) is None:
            raise ValueError("Only group membership add references are permitted.")
        body = {
            "@odata.id": f"{GRAPH_BASE_URL}/directoryObjects/{quote(member, safe='')}",
        }
        return self._request(
            "POST",
            path,
            capability=GraphCapability.GROUP_MEMBERS_READWRITE,
            json_body=body,
        )

    def delete_reference(
        self,
        path: str,
        *,
        capability: GraphCapability,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        if _MEMBER_REF_PATTERN.fullmatch(safe_path) is None:
            raise ValueError(
                "Only group membership reference deletions are permitted."
            )
        if capability is not GraphCapability.GROUP_MEMBERS_READWRITE:
            raise ValueError(
                "Group membership reference deletion requires GroupMember.ReadWrite.All."
            )
        return self._request(
            "DELETE",
            safe_path,
            capability=capability,
            json_body=None,
        )

    def delete_role_assignable_group_member_reference(
        self,
        path: str,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        if _MEMBER_REF_PATTERN.fullmatch(safe_path) is None:
            raise ValueError(
                "Only group membership reference deletions are permitted."
            )
        return self._request(
            "DELETE",
            safe_path,
            capabilities=_ROLE_ASSIGNABLE_MEMBER_REF_CAPABILITIES,
            json_body=None,
        )

    def delete_user_manager_reference(
        self,
        path: str,
        *,
        capability: GraphCapability,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        if _MANAGER_REF_PATTERN.fullmatch(safe_path) is None:
            raise ValueError("Only user manager reference deletions are permitted.")
        if capability is not GraphCapability.USER_MANAGER_READWRITE:
            raise ValueError("Manager reference deletion requires User.ReadWrite.All.")
        return self._request("DELETE", safe_path, capability=capability, json_body=None)

    def delete_user_app_role_assignment(
        self,
        path: str,
        *,
        capability: GraphCapability,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        if _APP_ROLE_ASSIGNMENT_PATTERN.fullmatch(safe_path) is None:
            raise ValueError("Only user app role assignment deletions are permitted.")
        if capability is not GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE:
            raise ValueError(
                "App role assignment deletion requires AppRoleAssignment.ReadWrite.All."
            )
        return self._request("DELETE", safe_path, capability=capability, json_body=None)

    def delete_directory_role_assignment(
        self,
        path: str,
        *,
        capability: GraphCapability,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        if _DIRECTORY_ROLE_ASSIGNMENT_PATTERN.fullmatch(safe_path) is None:
            raise ValueError("Only directory role assignment deletions are permitted.")
        if capability is not GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE:
            raise ValueError(
                "Directory role assignment deletion requires "
                "RoleManagement.ReadWrite.Directory."
            )
        return self._request("DELETE", safe_path, capability=capability, json_body=None)

    def admin_add_access_package(
        self,
        *,
        target_id: str,
        assignment_policy_id: str,
        access_package_id: str,
    ) -> GraphMutationResult:
        target = target_id.strip()
        policy = assignment_policy_id.strip()
        package = access_package_id.strip()
        if not target or not policy or not package:
            raise ValueError(
                "Target, assignment policy, and access package IDs are required."
            )
        body = {
            "requestType": "adminAdd",
            "assignment": {
                "targetId": target,
                "assignmentPolicyId": policy,
                "accessPackageId": package,
            },
        }
        return self.post(
            "/identityGovernance/entitlementManagement/assignmentRequests",
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            json_body=body,
        )

    def admin_remove_access_package(
        self,
        *,
        assignment_id: str,
    ) -> GraphMutationResult:
        frozen_id = assignment_id.strip()
        if not frozen_id:
            raise ValueError("Assignment ID is required.")
        body = {
            "requestType": "adminRemove",
            "assignment": {"id": frozen_id},
        }
        return self.post(
            "/identityGovernance/entitlementManagement/assignmentRequests",
            capability=GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            json_body=body,
        )

    def unassign_autopilot_user(self, autopilot_id: str) -> GraphMutationResult:
        device_id = autopilot_id.strip()
        if not device_id:
            raise ValueError("Autopilot device ID is required.")
        if "/" in device_id:
            raise ValueError("Autopilot device ID must not contain a path.")
        from urllib.parse import quote

        path = (
            "/deviceManagement/windowsAutopilotDeviceIdentities/"
            f"{quote(device_id, safe='')}/unassignUserFromDevice"
        )
        if _AUTOPILOT_UNASSIGN_PATTERN.fullmatch(path) is None:
            raise ValueError("Only Autopilot user unassignment is permitted.")
        return self._request(
            "POST",
            path,
            capability=GraphCapability.AUTOPILOT_DEVICES_READWRITE,
            json_body=None,
        )

    def delete_autopilot_device(self, autopilot_id: str) -> GraphMutationResult:
        device_id = autopilot_id.strip()
        if not device_id:
            raise ValueError("Autopilot device ID is required.")
        if "/" in device_id:
            raise ValueError("Autopilot device ID must not contain a path.")
        from urllib.parse import quote

        path = (
            "/deviceManagement/windowsAutopilotDeviceIdentities/"
            f"{quote(device_id, safe='')}"
        )
        if _AUTOPILOT_DELETE_PATTERN.fullmatch(path) is None:
            raise ValueError("Only exact Autopilot registration deletion is permitted.")
        return self._request(
            "DELETE",
            path,
            capability=GraphCapability.AUTOPILOT_DEVICES_READWRITE,
            json_body=None,
        )

    def delete_managed_device(self, managed_device_id: str) -> GraphMutationResult:
        device_id = managed_device_id.strip()
        if not device_id:
            raise ValueError("Intune managed-device ID is required.")
        if "/" in device_id:
            raise ValueError("Intune managed-device ID must not contain a path.")
        from urllib.parse import quote

        path = f"/deviceManagement/managedDevices/{quote(device_id, safe='')}"
        if _MANAGED_DEVICE_DELETE_PATTERN.fullmatch(path) is None:
            raise ValueError("Only exact Intune managed-device deletion is permitted.")
        return self._request(
            "DELETE",
            path,
            capability=GraphCapability.MANAGED_DEVICES_READWRITE,
            json_body=None,
        )

    def delete_user(self, user_id: str) -> GraphMutationResult:
        object_id = user_id.strip()
        if not object_id:
            raise ValueError("User object ID is required.")
        if "/" in object_id:
            raise ValueError("User object ID must not contain a path.")
        from urllib.parse import quote

        path = f"/users/{quote(object_id, safe='')}"
        if _USER_DELETE_PATTERN.fullmatch(path) is None:
            raise ValueError("Only exact Entra user deletion is permitted.")
        return self._request(
            "DELETE",
            path,
            capability=GraphCapability.USER_DELETE,
            json_body=None,
        )

    def delete_temporary_access_pass_method(
        self,
        user_id: str,
        method_id: str,
    ) -> GraphMutationResult:
        object_id = user_id.strip()
        method = method_id.strip()
        if not object_id or "/" in object_id:
            raise ValueError("User object ID is required.")
        if not method or "/" in method:
            raise ValueError("TAP method ID is required.")
        from urllib.parse import quote

        path = (
            f"/users/{quote(object_id, safe='')}/authentication/"
            f"temporaryAccessPassMethods/{quote(method, safe='')}"
        )
        if _TAP_METHOD_DELETE_PATTERN.fullmatch(path) is None:
            raise ValueError("Only Temporary Access Pass method deletion is permitted.")
        return self._request(
            "DELETE",
            path,
            capability=GraphCapability.USER_TAP_READWRITE,
            json_body=None,
        )

    def delete(
        self,
        path: str,
        *,
        capability: GraphCapability,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        return self._request(
            "DELETE",
            safe_path,
            capability=capability,
            json_body=None,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        capability: GraphCapability | None = None,
        capabilities: frozenset[GraphCapability] | None = None,
        json_body: Mapping[str, object] | None,
    ) -> GraphMutationResult:
        safe_path = "/" + path.lstrip("/")
        if capabilities is None:
            if capability is None:
                raise ValueError("A Graph capability is required for mutation.")
            scope = frozenset({capability})
        else:
            if capability is not None:
                raise ValueError("Pass either capability or capabilities, not both.")
            scope = capabilities
        token = self._auth.acquire_access_token(scope)
        refreshed = False
        started = time.monotonic()
        try:
            response = self._send(method, safe_path, token, json_body)
        except (requests.RequestException, OSError) as error:
            raise GraphNetworkError(
                GraphErrorDetails(
                    status=None,
                    code="network_error",
                    message=(
                        "Microsoft Graph mutation could not be completed: "
                        f"{type(error).__name__}"
                    ),
                )
            ) from error

        duration_ms = int((time.monotonic() - started) * 1000)
        self._logger.info(
            "Graph %s %s status=%s duration_ms=%s request_id=%s",
            method,
            _safe_log_path(safe_path),
            response.status_code,
            duration_ms,
            response.headers.get("request-id"),
        )

        if response.status_code == 401 and not refreshed:
            token = self._auth.acquire_access_token(
                scope,
                force_refresh=True,
            )
            refreshed = True
            started = time.monotonic()
            try:
                response = self._send(method, safe_path, token, json_body)
            except (requests.RequestException, OSError) as error:
                raise GraphNetworkError(
                    GraphErrorDetails(
                        status=None,
                        code="network_error",
                        message=(
                            "Microsoft Graph mutation could not be completed: "
                            f"{type(error).__name__}"
                        ),
                    )
                ) from error
            duration_ms = int((time.monotonic() - started) * 1000)
            self._logger.info(
                "Graph %s %s status=%s duration_ms=%s request_id=%s",
                method,
                _safe_log_path(safe_path),
                response.status_code,
                duration_ms,
                response.headers.get("request-id"),
            )

        if 200 <= response.status_code < 300:
            payload: dict[str, Any] | None = None
            if response.content:
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict):
                        payload = parsed
                except ValueError:
                    payload = None
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            return GraphMutationResult(
                success=True,
                status=response.status_code,
                request_id=response.headers.get("request-id"),
                payload=payload,
                location=response.headers.get("Location"),
                retry_after=retry_after,
            )

        details = _error_details(response, 0, None, token)
        if response.status_code == 403:
            raise GraphPermissionError(details)
        if response.status_code == 401:
            raise GraphAuthenticationExpiredError(details)
        raise GraphRequestError(details)

    def _send(
        self,
        method: str,
        path: str,
        token: str,
        json_body: Mapping[str, object] | None,
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        url = f"{GRAPH_BASE_URL}{path}"
        kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": self._timeout,
        }
        if json_body is not None:
            kwargs["json"] = dict(json_body)
        if method == "POST":
            return self._http.post(url, **kwargs)
        if method == "DELETE":
            return self._http.delete(url, **kwargs)
        return self._http.patch(url, **kwargs)


def _parse_retry_after(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        return None


class GraphMutationResult:
    __slots__ = (
        "success",
        "status",
        "request_id",
        "payload",
        "location",
        "retry_after",
    )

    def __init__(
        self,
        *,
        success: bool,
        status: int,
        request_id: str | None,
        payload: dict[str, Any] | None,
        location: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        self.success = success
        self.status = status
        self.request_id = request_id
        self.payload = payload
        self.location = location
        self.retry_after = retry_after

    def __repr__(self) -> str:
        return (
            f"GraphMutationResult(success={self.success}, status={self.status}, "
            f"request_id={self.request_id})"
        )
