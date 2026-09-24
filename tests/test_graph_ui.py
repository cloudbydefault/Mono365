import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.core.deployment import DeploymentConfig, DeploymentConfigStore
from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, SettingsStore
from mono365.graph.models import (
    GraphConnection,
    GraphConnectionState,
    GraphSession,
    LiveTargetResolution,
    OperatorIdentity,
    ResolutionStatus,
)
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity, TargetType
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.graph_state import GraphStateController
from mono365.ui.main_window import MainWindow
from mono365.ui.targets import TargetBasketDialog


TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 24, 10, 42)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _target() -> TargetIdentity:
    return TargetIdentity(
        TargetType.USER,
        "user-1",
        "John Smith",
        "john@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
    )


def test_header_connection_and_wrong_tenant_states(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    deployment_store = DeploymentConfigStore(paths.deployment_file)
    deployment_store.save(
        DeploymentConfig(TENANT, "22222222-2222-4222-8222-222222222222", "Example Corp")
    )
    window = MainWindow(
        paths,
        SettingsStore(paths.settings_file),
        AppSettings(),
        deployment_store=deployment_store,
    )
    assert window._identities_view._graph is window._graph_controller
    assert window._devices_view._graph is window._graph_controller
    session = GraphSession(
        TENANT,
        "Example Admin",
        "admin@example.test",
        "home",
        frozenset(),
        NOW,
        OperatorIdentity("operator", "Example Admin", "admin@example.test", None),
    )

    window._update_graph_connection(
        GraphConnection(
            GraphConnectionState.PERMISSION_LIMITED,
            TENANT,
            session,
        )
    )
    assert window._tenant_status.text() == "Tenant: Example Corp"
    assert "Permission limited" in window._graph_status.text()
    assert "admin@example.test" in window._graph_status.text()

    window._update_graph_connection(
        GraphConnection(
            GraphConnectionState.WRONG_TENANT,
            TENANT,
            safe_message="Wrong tenant",
        )
    )
    assert window._graph_status.text() == "Graph: Wrong tenant"
    assert "Wrong tenant" in window._settings_view.graph_status.text()
    assert "Wrong tenant" in window._home_view.tenant_panel.value_label.text()
    window.close()


def test_target_validation_result_renders_and_signout_preserves_basket(
    qapp: QApplication,
) -> None:
    target = _target()
    targets = TargetSelectionStore()
    targets.add(target)
    service = GraphSessionService(None)
    controller = GraphStateController(service)
    dialog = TargetBasketDialog(targets, graph=controller)
    service.resolutions.put(
        LiveTargetResolution(
            target,
            ResolutionStatus.VERIFIED,
            TENANT,
            NOW,
        )
    )
    qapp.processEvents()

    assert "Verified" in dialog.list_widget.item(0).text()
    assert "10:42" in dialog.list_widget.item(0).text()

    controller.sign_out()
    qapp.processEvents()
    assert "Not validated" in dialog.list_widget.item(0).text()
    assert targets.snapshot() == (target,)
    dialog.close()
