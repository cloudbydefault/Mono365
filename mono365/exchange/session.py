"""Exchange Online session lifecycle and tenant binding."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass

from mono365.exchange.discovery import probe_environment
from mono365.exchange.errors import ExchangeSessionError
from mono365.exchange.models import (
    ExchangeConnectionInfo,
    ExchangeEnvironmentProbe,
    ExchangeSessionStatus,
)
from mono365.exchange.worker import ExchangeWorkerClient, connect_timeout_s

_WRONG_TENANT_MESSAGE = (
    "Exchange Online connected to a different tenant. The Exchange session was closed."
)


def normalize_tenant_id(value: str | None) -> str:
    if not value:
        return ""
    return value.strip().casefold().replace("{", "").replace("}", "")


@dataclass(slots=True)
class ExchangeSessionState:
    status: ExchangeSessionStatus = ExchangeSessionStatus.DISCONNECTED
    connection: ExchangeConnectionInfo | None = None
    bound_graph_tenant_id: str | None = None
    last_error: str | None = None
    environment: ExchangeEnvironmentProbe | None = None
    graph_generation: int = 0


class ExchangeSessionService:
    """Manages Exchange worker connection bound to the current Graph tenant."""

    def __init__(self, *, worker: ExchangeWorkerClient | None = None) -> None:
        self._worker = worker or ExchangeWorkerClient()
        self._state = ExchangeSessionState()
        self._logger = logging.getLogger(__name__)

    @property
    def state(self) -> ExchangeSessionState:
        return self._state

    def refresh_environment_probe(self) -> ExchangeEnvironmentProbe:
        pwsh_path = shutil.which("pwsh")
        if pwsh_path is None:
            probe = ExchangeEnvironmentProbe(
                powershell_available=False,
                module_installed=False,
                module_version=None,
                powershell_path=None,
            )
            self._state.environment = probe
            self._state.status = ExchangeSessionStatus.POWERSHELL_MISSING
            return probe
        if not self._worker.is_running:
            try:
                self._worker.start()
            except ExchangeSessionError:
                probe = ExchangeEnvironmentProbe(
                    powershell_available=True,
                    module_installed=False,
                    module_version=None,
                    powershell_path=pwsh_path,
                )
                self._state.environment = probe
                self._state.status = ExchangeSessionStatus.BROKEN
                return probe
        probe = probe_environment(self._worker)
        self._state.environment = probe
        if not probe.module_installed:
            self._state.status = ExchangeSessionStatus.MODULE_MISSING
        elif self._state.status in {
            ExchangeSessionStatus.POWERSHELL_MISSING,
            ExchangeSessionStatus.MODULE_MISSING,
        }:
            self._state.status = ExchangeSessionStatus.DISCONNECTED
        return probe

    def connect(
        self,
        *,
        user_principal_name: str,
        graph_tenant_id: str,
        graph_generation: int,
    ) -> ExchangeSessionState:
        self.refresh_environment_probe()
        env = self._state.environment
        if env is None or not env.powershell_available:
            self._state.status = ExchangeSessionStatus.POWERSHELL_MISSING
            self._state.last_error = "PowerShell 7 is required."
            return self._state
        if not env.module_installed:
            self._state.status = ExchangeSessionStatus.MODULE_MISSING
            self._state.last_error = (
                "ExchangeOnlineManagement is required. Install with: "
                "Install-Module ExchangeOnlineManagement -Scope CurrentUser"
            )
            return self._state
        self._state.status = ExchangeSessionStatus.AUTHENTICATING
        try:
            self._worker.request("import_module")
            self._worker.request(
                "connect_exchange",
                {"user_principal_name": user_principal_name},
                timeout_s=connect_timeout_s(),
            )
            info = self._read_connection_info()
        except Exception as error:
            self._state.status = ExchangeSessionStatus.BROKEN
            self._state.last_error = str(error)
            self.disconnect()
            return self._state
        if normalize_tenant_id(info.tenant_id) != normalize_tenant_id(graph_tenant_id):
            self._logger.warning("Exchange tenant mismatch; disconnecting.")
            self.disconnect()
            self._state.status = ExchangeSessionStatus.WRONG_TENANT
            self._state.last_error = _WRONG_TENANT_MESSAGE
            return self._state
        self._state.connection = info
        self._state.bound_graph_tenant_id = graph_tenant_id
        self._state.graph_generation = graph_generation
        self._state.status = ExchangeSessionStatus.CONNECTED
        self._state.last_error = None
        return self._state

    def disconnect(self) -> None:
        if self._worker.is_running:
            try:
                self._worker.request("disconnect_exchange", timeout_s=30.0)
            except Exception:
                pass
        self._worker.shutdown()
        self._state.connection = None
        self._state.bound_graph_tenant_id = None
        if self._state.status not in {
            ExchangeSessionStatus.WRONG_TENANT,
            ExchangeSessionStatus.MODULE_MISSING,
            ExchangeSessionStatus.POWERSHELL_MISSING,
        }:
            self._state.status = ExchangeSessionStatus.DISCONNECTED

    def on_graph_session_changed(self, *, generation: int) -> None:
        if self._state.graph_generation != generation:
            self.disconnect()

    def ensure_connected_for_tenant(self, graph_tenant_id: str) -> bool:
        if self._state.status is not ExchangeSessionStatus.CONNECTED:
            return False
        if self._state.connection is None:
            return False
        return (
            normalize_tenant_id(self._state.connection.tenant_id)
            == normalize_tenant_id(graph_tenant_id)
        )

    def verify_connection_active(self) -> bool:
        if self._state.status is not ExchangeSessionStatus.CONNECTED:
            return False
        try:
            info = self._read_connection_info()
        except Exception:
            self._state.status = ExchangeSessionStatus.BROKEN
            self._state.connection = None
            return False
        bound = self._state.bound_graph_tenant_id
        if bound and normalize_tenant_id(info.tenant_id) != normalize_tenant_id(bound):
            self.disconnect()
            self._state.status = ExchangeSessionStatus.WRONG_TENANT
            self._state.last_error = _WRONG_TENANT_MESSAGE
            return False
        self._state.connection = info
        return True

    def worker_client(self) -> ExchangeWorkerClient:
        return self._worker

    def _read_connection_info(self) -> ExchangeConnectionInfo:
        response = self._worker.request("get_connection_information")
        if not response.ok or response.result is None:
            raise ExchangeSessionError(
                response.error_message or "Could not read Exchange connection.",
                code=response.error_code or "connection_read_failed",
            )
        connections = response.result.get("connections")
        if not isinstance(connections, list) or not connections:
            raise ExchangeSessionError(
                "Exchange Online is not connected.",
                code="not_connected",
            )
        first = connections[0]
        if not isinstance(first, dict):
            raise ExchangeSessionError("Invalid Exchange connection payload.")
        return ExchangeConnectionInfo(
            tenant_id=str(first.get("tenant_id") or ""),
            user_principal_name=str(first.get("user_principal_name") or ""),
            connection_id=str(first.get("connection_id") or ""),
            token_expiry_utc=(
                str(first.get("token_expiry_utc"))
                if first.get("token_expiry_utc")
                else None
            ),
            module_version=(
                self._state.environment.module_version
                if self._state.environment
                else None
            ),
        )
