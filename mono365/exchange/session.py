"""Exchange Online session lifecycle and tenant binding."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any

from mono365.exchange.connection_select import select_active_connection
from mono365.exchange.discovery import probe_environment
from mono365.exchange.errors import (
    ExchangeError,
    ExchangeProtocolError,
    ExchangeSessionError,
)
from mono365.exchange.models import (
    ExchangeConnectionInfo,
    ExchangeEnvironmentProbe,
    ExchangeSessionStatus,
)
from mono365.exchange.module_version import module_version_supported
from mono365.exchange.safe_errors import sanitize_exchange_error
from mono365.exchange.tenant import normalize_tenant_id
from mono365.exchange.worker import ExchangeWorkerClient, connect_timeout_s
from mono365.powershell.resolve import pwsh_missing_message, resolve_pwsh_executable

_WRONG_TENANT_MESSAGE = (
    "Exchange Online connected to a different tenant. The Exchange session was closed."
)


@dataclass(slots=True)
class ExchangeSessionState:
    status: ExchangeSessionStatus = ExchangeSessionStatus.DISCONNECTED
    connection: ExchangeConnectionInfo | None = None
    bound_graph_tenant_id: str | None = None
    last_error: str | None = None
    environment: ExchangeEnvironmentProbe | None = None
    graph_generation: int = 0
    expected_user_principal_name: str | None = None


class ExchangeSessionService:
    """Manages Exchange worker connection bound to the current Graph tenant."""

    def __init__(self, *, worker: ExchangeWorkerClient | None = None) -> None:
        self._worker = worker or ExchangeWorkerClient()
        self._state = ExchangeSessionState()
        self._logger = logging.getLogger(__name__)
        self._lifecycle_epoch = 0
        self._lifecycle_lock = threading.Lock()

    @property
    def state(self) -> ExchangeSessionState:
        return self._state

    @property
    def lifecycle_epoch(self) -> int:
        return self._lifecycle_epoch

    def begin_connect(self) -> int:
        with self._lifecycle_lock:
            self._lifecycle_epoch += 1
            return self._lifecycle_epoch

    def refresh_environment_probe(self) -> ExchangeEnvironmentProbe:
        pwsh_path = resolve_pwsh_executable()
        if pwsh_path is None:
            missing = pwsh_missing_message()
            probe = ExchangeEnvironmentProbe(
                powershell_available=False,
                module_installed=False,
                module_version=None,
                powershell_path=None,
            )
            self._state.environment = probe
            self._state.status = ExchangeSessionStatus.POWERSHELL_MISSING
            self._state.last_error = missing
            return probe
        if isinstance(self._worker, ExchangeWorkerClient):
            self._worker.bind_powershell_executable(pwsh_path)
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
        try:
            probe = probe_environment(self._worker)
        except ExchangeError as error:
            probe = ExchangeEnvironmentProbe(
                powershell_available=True,
                module_installed=False,
                module_version=None,
                powershell_path=pwsh_path,
            )
            self._state.environment = probe
            self._state.status = ExchangeSessionStatus.BROKEN
            self._state.last_error = sanitize_exchange_error(error.message)
            return probe
        self._state.environment = probe
        if not probe.module_installed:
            self._state.status = ExchangeSessionStatus.MODULE_MISSING
            self._state.last_error = (
                "ExchangeOnlineManagement is required. Install with: "
                "Install-Module ExchangeOnlineManagement -Scope CurrentUser"
            )
        elif not module_version_supported(probe.module_version):
            self._state.status = ExchangeSessionStatus.MODULE_UNSUPPORTED
            version = probe.module_version or "unknown"
            self._state.last_error = (
                f"ExchangeOnlineManagement {version} is unsupported. "
                "Version 3.0.0 or later is required."
            )
        elif self._state.status in {
            ExchangeSessionStatus.POWERSHELL_MISSING,
            ExchangeSessionStatus.MODULE_MISSING,
            ExchangeSessionStatus.MODULE_UNSUPPORTED,
        }:
            self._state.status = ExchangeSessionStatus.DISCONNECTED
        return probe

    def connect(
        self,
        *,
        user_principal_name: str,
        graph_tenant_id: str,
        graph_generation: int,
        lifecycle_epoch: int | None = None,
    ) -> ExchangeSessionState:
        captured_epoch = (
            self._lifecycle_epoch if lifecycle_epoch is None else lifecycle_epoch
        )
        if not self._epoch_is_current(captured_epoch):
            return self._state
        self.refresh_environment_probe()
        if not self._epoch_is_current(captured_epoch):
            return self._state
        env = self._state.environment
        if env is None or not env.powershell_available:
            self._state.status = ExchangeSessionStatus.POWERSHELL_MISSING
            self._state.last_error = pwsh_missing_message()
            return self._state
        if not env.module_installed:
            self._state.status = ExchangeSessionStatus.MODULE_MISSING
            return self._state
        if not module_version_supported(env.module_version):
            self._state.status = ExchangeSessionStatus.MODULE_UNSUPPORTED
            return self._state
        with self._lifecycle_lock:
            if captured_epoch != self._lifecycle_epoch:
                return self._state
            self._state.status = ExchangeSessionStatus.AUTHENTICATING
            self._state.expected_user_principal_name = user_principal_name
        worker_instance_id = self._worker.instance_id
        try:
            self._worker.request("import_module")
            worker_instance_id = self._worker.instance_id
            if not self._epoch_is_current(captured_epoch):
                self._cleanup_stale_connect(worker_instance_id)
                return self._state
            self._worker.request(
                "connect_exchange",
                {"user_principal_name": user_principal_name},
                timeout_s=connect_timeout_s(),
            )
            if not self._epoch_is_current(captured_epoch):
                self._cleanup_stale_connect(worker_instance_id)
                return self._state
            info = self._read_connection_info(
                expected_tenant_id=graph_tenant_id,
                expected_user_principal_name=user_principal_name,
                lifecycle_epoch=captured_epoch,
            )
        except ExchangeSessionError as error:
            if error.code == "wrong_tenant":
                return self._state
            if not self._epoch_is_current(captured_epoch):
                self._cleanup_stale_connect(worker_instance_id)
                return self._state
            self._state.status = ExchangeSessionStatus.BROKEN
            self._state.last_error = sanitize_exchange_error(error.message)
            self.disconnect_best_effort()
            return self._state
        except Exception as error:
            if not self._epoch_is_current(captured_epoch):
                self._cleanup_stale_connect(worker_instance_id)
                return self._state
            self._state.status = ExchangeSessionStatus.BROKEN
            self._state.last_error = sanitize_exchange_error(str(error))
            self.disconnect_best_effort()
            return self._state
        with self._lifecycle_lock:
            if captured_epoch == self._lifecycle_epoch:
                self._state.connection = info
                self._state.bound_graph_tenant_id = graph_tenant_id
                self._state.graph_generation = graph_generation
                self._state.status = ExchangeSessionStatus.CONNECTED
                self._state.last_error = None
                return self._state
        self._cleanup_stale_connect(worker_instance_id)
        return self._state

    def invalidate_local_state(self) -> None:
        with self._lifecycle_lock:
            self._lifecycle_epoch += 1
            self._state.connection = None
            self._state.bound_graph_tenant_id = None
            self._state.expected_user_principal_name = None
            if self._state.status not in {
                ExchangeSessionStatus.WRONG_TENANT,
                ExchangeSessionStatus.MODULE_MISSING,
                ExchangeSessionStatus.POWERSHELL_MISSING,
                ExchangeSessionStatus.MODULE_UNSUPPORTED,
            }:
                self._state.status = ExchangeSessionStatus.DISCONNECTED

    def disconnect(self) -> None:
        self.disconnect_best_effort()

    def teardown_remote_best_effort(self) -> None:
        """Remote Disconnect-ExchangeOnline + worker shutdown only (no epoch bump)."""
        if self._worker.is_running:
            try:
                self._worker.request("disconnect_exchange", timeout_s=5.0)
            except Exception:
                pass
        self._worker.shutdown(wait_s=2.0)

    def disconnect_best_effort(self) -> None:
        self.invalidate_local_state()
        self.teardown_remote_best_effort()

    def shutdown_bounded(self, *, wait_s: float = 2.0) -> None:
        self.invalidate_local_state()
        self._worker.shutdown_bounded(wait_s=wait_s)

    def on_graph_session_changed(self, *, generation: int) -> None:
        if self._state.graph_generation != generation:
            self.invalidate_local_state()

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
        bound = self._state.bound_graph_tenant_id
        upn = self._state.expected_user_principal_name
        if not bound:
            return False
        try:
            info = self._read_connection_info(
                expected_tenant_id=bound,
                expected_user_principal_name=upn,
            )
        except Exception:
            self._state.status = ExchangeSessionStatus.BROKEN
            self._state.connection = None
            return False
        self._state.connection = info
        return True

    def worker_client(self) -> ExchangeWorkerClient:
        return self._worker

    def _epoch_is_current(self, epoch: int) -> bool:
        return epoch == self._lifecycle_epoch

    def _cleanup_stale_connect(self, worker_instance_id: int) -> None:
        worker = self._worker
        if getattr(worker, "instance_id", None) != worker_instance_id:
            return
        if not worker.is_running:
            return
        try:
            worker.request("disconnect_exchange", timeout_s=5.0)
        except Exception:
            pass
        if getattr(worker, "instance_id", None) == worker_instance_id:
            worker.shutdown(wait_s=2.0)

    def _read_connection_info(
        self,
        *,
        expected_tenant_id: str,
        expected_user_principal_name: str | None = None,
        lifecycle_epoch: int | None = None,
    ) -> ExchangeConnectionInfo:
        response = self._worker.request("get_connection_information")
        if not response.ok or response.result is None:
            raise ExchangeSessionError(
                response.error_message or "Could not read Exchange connection.",
                code=response.error_code or "connection_read_failed",
            )
        connections = response.result.get("connections")
        if not isinstance(connections, list):
            raise ExchangeSessionError(
                "Exchange Online is not connected.",
                code="not_connected",
            )
        rows = [row for row in connections if isinstance(row, dict)]
        selection = select_active_connection(
            rows,
            expected_tenant_id=expected_tenant_id,
            expected_user_principal_name=expected_user_principal_name,
        )
        if selection.wrong_tenant_active:
            if (
                lifecycle_epoch is not None
                and lifecycle_epoch != self._lifecycle_epoch
            ):
                raise ExchangeSessionError(
                    "Exchange Online is not connected.",
                    code="not_connected",
                )
            self._worker.request("disconnect_exchange", timeout_s=5.0)
            self._worker.shutdown(wait_s=2.0)
            self.invalidate_local_state()
            self._state.status = ExchangeSessionStatus.WRONG_TENANT
            self._state.last_error = _WRONG_TENANT_MESSAGE
            raise ExchangeSessionError(
                _WRONG_TENANT_MESSAGE,
                code="wrong_tenant",
            )
        if selection.row is None:
            raise ExchangeSessionError(
                "Exchange Online is not connected.",
                code="not_connected",
            )
        row = selection.row
        return _connection_info_from_row(
            row,
            module_version=(
                self._state.environment.module_version
                if self._state.environment
                else None
            ),
        )


def _connection_info_from_row(
    row: dict[str, Any],
    *,
    module_version: str | None,
) -> ExchangeConnectionInfo:
    return ExchangeConnectionInfo(
        tenant_id=str(row.get("tenant_id") or ""),
        user_principal_name=str(row.get("user_principal_name") or ""),
        connection_id=str(row.get("connection_id") or ""),
        state=str(row.get("state") or ""),
        token_expiry_utc=(
            str(row.get("token_expiry_utc")) if row.get("token_expiry_utc") else None
        ),
        module_version=module_version,
    )
