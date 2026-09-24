import os
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLineEdit

from mono365.core.deployment import DeploymentConfig, DeploymentConfigStore
from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode, SettingsStore
from mono365.graph.models import GraphConfiguration
from mono365.graph.session import GraphSessionService
from datetime import datetime

from mono365.targets.models import TargetIdentity, TargetType
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.deployment_setup import DeploymentSetupDialog
from mono365.ui.main_window import MainWindow
from mono365.ui.views.settings import SettingsView


TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "33333333-3333-4333-8333-333333333333"
CLIENT_A = "22222222-2222-4222-8222-222222222222"
CLIENT_B = "44444444-4444-4444-8444-444444444444"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _deployment(org: str | None = "Example Corp") -> DeploymentConfig:
    return DeploymentConfig(TENANT_A, CLIENT_A, organization_name=org)


def test_legacy_graph_keys_in_settings_are_ignored_safely(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        '{"graph_tenant_id": "11111111-1111-4111-8111-111111111111", '
        '"graph_client_id": "22222222-2222-4222-8222-222222222222", '
        '"report_source_mode": "local"}',
        encoding="utf-8",
    )
    settings = SettingsStore(path).load()
    assert settings == AppSettings()
    store = SettingsStore(path)
    store.save(AppSettings())
    assert "graph_tenant_id" not in store.path.read_text(encoding="utf-8")


def test_report_save_does_not_modify_deployment_json(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    deployment_store = DeploymentConfigStore(paths.deployment_file)
    deployment_store.save(_deployment())
    settings_store = SettingsStore(paths.settings_file)
    window = MainWindow(paths, settings_store, deployment_store=deployment_store)
    window._graph_controller.configure = MagicMock()

    window._save_report_settings(
        AppSettings(
            report_source_mode=ReportSourceMode.EXTERNAL,
            external_report_source=str(tmp_path / "reports"),
        )
    )

    assert deployment_store.load() == _deployment()
    window._graph_controller.configure.assert_not_called()
    window.close()


def test_deployment_setup_does_not_modify_report_settings(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    settings_store = SettingsStore(paths.settings_file)
    settings_store.save(
        AppSettings(
            report_source_mode=ReportSourceMode.LOCAL,
            external_report_source="/remembered/path",
        )
    )
    deployment_store = DeploymentConfigStore(paths.deployment_file)
    window = MainWindow(paths, settings_store, deployment_store=deployment_store)

    deployment = _deployment("Saved Org")
    deployment_store.save(deployment)
    window._apply_deployment(deployment)

    assert settings_store.load().external_report_source == "/remembered/path"
    assert deployment_store.load().organization_name == "Saved Org"
    window.close()


def test_normal_graph_panel_has_no_tenant_or_client_line_edits(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    view = SettingsView(paths, AppSettings())
    placeholders = {
        edit.placeholderText().casefold()
        for edit in view.findChildren(QLineEdit)
    }
    assert "tenant id" not in placeholders
    assert "client id" not in placeholders
    assert "application" not in placeholders


def test_deployment_missing_enables_powershell_test_sign_in(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    assert window._settings_view.graph_connect_button.isEnabled()
    assert "Coco-compatible test sign-in" in window._settings_view.graph_status.text()
    window.close()


def test_deployment_configured_enables_sign_in_and_shows_organization(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    deployment_store = DeploymentConfigStore(paths.deployment_file)
    deployment_store.save(_deployment("FLOA"))
    window = MainWindow(paths, SettingsStore(paths.settings_file), deployment_store=deployment_store)
    assert window._settings_view.graph_connect_button.isEnabled()
    assert "FLOA" in window._settings_view.graph_status.text()
    assert window._tenant_status.text() == "Tenant: FLOA"
    window.close()


def test_deployment_setup_dialog_saves_valid_config(
    qapp: QApplication,
) -> None:
    dialog = DeploymentSetupDialog()
    dialog.organization_name.setText("Example Corp")
    dialog.tenant_id.setText(TENANT_A)
    dialog.client_id.setText(CLIENT_A)
    dialog._save()
    assert dialog.deployment == _deployment("Example Corp")


def test_deployment_change_clears_graph_state_but_preserves_targets(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    deployment_store = DeploymentConfigStore(paths.deployment_file)
    deployment_store.save(_deployment())
    window = MainWindow(paths, SettingsStore(paths.settings_file), deployment_store=deployment_store)
    window._targets.add(
        TargetIdentity(
            TargetType.USER,
            "user-1",
            "User",
            "user@example.test",
            "Entra_Users_Properties",
            Path("/reports/users.csv"),
            datetime(2026, 9, 24, 10, 0),
        )
    )
    service = window._graph_controller.service
    service.resolutions.set_tenant(TENANT_A)

    window._apply_deployment(DeploymentConfig(TENANT_B, CLIENT_B, organization_name="Other"))

    assert service.resolutions.snapshot() == ()
    assert window._targets.count == 1
    window.close()


def test_graph_client_id_change_resets_session() -> None:
    service = GraphSessionService(GraphConfiguration(TENANT_A, CLIENT_A))
    service.configure(GraphConfiguration(TENANT_A, CLIENT_A))
    before = service.generation
    service.configure(GraphConfiguration(TENANT_A, CLIENT_B))
    assert service.generation > before
    assert service.session is None


def test_graph_tenant_id_change_resets_session() -> None:
    service = GraphSessionService(GraphConfiguration(TENANT_A, CLIENT_A))
    service.configure(GraphConfiguration(TENANT_A, CLIENT_A))
    before = service.generation
    service.configure(GraphConfiguration(TENANT_B, CLIENT_A))
    assert service.generation > before
    assert service.session is None
