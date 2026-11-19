"""Thread-safe live export operation context (worker-safe, no Qt)."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    export_configuration_fingerprint,
)
from mono365.teams.export.errors import TeamsExportCancelledError, TeamsExportNotAuthorizedError
from mono365.teams.export.live_authorization import deployment_fingerprint


@dataclass
class ExportRuntimeBinding:
    """Latest deployment/export configuration readable from the export worker."""

    _lock: threading.Lock = field(default_factory=threading.Lock)
    _deployment: DeploymentConfig | None = None
    _export_config: TeamsExportDeploymentConfig = field(
        default_factory=TeamsExportDeploymentConfig
    )

    def update(
        self,
        deployment: DeploymentConfig | None,
        export_config: TeamsExportDeploymentConfig,
    ) -> None:
        with self._lock:
            self._deployment = deployment
            self._export_config = export_config

    def read(self) -> tuple[DeploymentConfig | None, TeamsExportDeploymentConfig]:
        with self._lock:
            return self._deployment, self._export_config

    def fingerprints(self) -> tuple[str, str]:
        with self._lock:
            deployment = self._deployment
            export_config = self._export_config
        if deployment is None:
            client = export_config.application_client_id or ""
            return "", f"none:{int(export_config.enabled)}:{client.casefold()}"
        return deployment_fingerprint(deployment), export_configuration_fingerprint(
            deployment, export_config
        )


@dataclass
class LiveExportOperationContext:
    """Cancellation and invalidation for a single in-flight export."""

    run_token: int
    session_generation: int
    operator_object_id: str
    deployment_fingerprint: str
    export_config_fingerprint: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    invalidated_event: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _invalidation_reason: str | None = field(default=None, repr=False)

    def cancel(self, *, reason: str = "cancelled") -> None:
        with self._lock:
            self._invalidation_reason = reason
        self.cancel_event.set()

    def invalidate(self, *, reason: str = "invalidated") -> None:
        with self._lock:
            self._invalidation_reason = reason
        self.invalidated_event.set()
        self.cancel_event.set()

    def is_stopped(self) -> bool:
        return self.cancel_event.is_set() or self.invalidated_event.is_set()

    def assert_may_continue(self) -> None:
        if self.cancel_event.is_set():
            raise TeamsExportCancelledError()
        if self.invalidated_event.is_set():
            raise TeamsExportNotAuthorizedError(
                self._invalidation_reason or "Export authorization is no longer valid."
            )

    def assert_runtime_unchanged(
        self,
        *,
        session_generation: int | None,
        operator_object_id: str | None,
        binding: ExportRuntimeBinding,
    ) -> None:
        self.assert_may_continue()
        if session_generation is None or session_generation != self.session_generation:
            raise TeamsExportNotAuthorizedError("Graph session changed during export.")
        if not operator_object_id or operator_object_id != self.operator_object_id:
            raise TeamsExportNotAuthorizedError("Signed-in operator changed during export.")
        deployment_fp, export_fp = binding.fingerprints()
        if deployment_fp != self.deployment_fingerprint:
            raise TeamsExportNotAuthorizedError(
                "Deployment configuration changed during export."
            )
        if export_fp != self.export_config_fingerprint:
            raise TeamsExportNotAuthorizedError(
                "Teams Export configuration changed during export."
            )