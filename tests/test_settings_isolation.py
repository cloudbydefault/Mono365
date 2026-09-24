import os
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode, SettingsStore
from mono365.graph.models import GraphConfiguration
from mono365.graph.session import GraphSessionService
from mono365.ui.main_window import MainWindow
from mono365.ui.views.settings import SettingsView


TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "33333333-3333-4333-8333-333333333333"
CLIENT_A = "22222222-2222-4222-8222-222222222222"
CLIENT_B = "44444444-4444-4444-8444-444444444444"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _saved_settings() -> AppSettings:
    return AppSettings(
        report_source_mode=ReportSourceMode.LOCAL,
        confirm_destructive_actions=True,
        graph_tenant_id=TENANT_A,
        graph_client_id=CLIENT_A,
    )


def test_report_candidate_omits_graph_editor_values(qapp: QApplication, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    view = SettingsView(paths, _saved_settings())
    view.graph_tenant_id.setText(TENANT_B)
    view.graph_client_id.setText(CLIENT_B)

    candidate = view._candidate_settings()

    assert candidate is not None
    assert candidate.graph_tenant_id is None
    assert candidate.graph_client_id is None


def test_report_save_preserves_saved_graph_config(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    store = SettingsStore(paths.settings_file)
    store.save(_saved_settings())
    window = MainWindow(paths, store)
    window._graph_controller.configure = MagicMock()
    window._settings_view.graph_tenant_id.setText(TENANT_B)
    window._settings_view.graph_client_id.setText(CLIENT_B)
    unsaved_graph_text = (
        window._settings_view.graph_tenant_id.text(),
        window._settings_view.graph_client_id.text(),
    )

    window._save_report_settings(
        AppSettings(
            report_source_mode=ReportSourceMode.EXTERNAL,
            external_report_source=str(tmp_path / "reports"),
        )
    )

    persisted = store.load()
    assert persisted.graph_tenant_id == TENANT_A
    assert persisted.graph_client_id == CLIENT_A
    assert persisted.report_source_mode is ReportSourceMode.EXTERNAL
    window._graph_controller.configure.assert_not_called()
    assert (
        window._settings_view.graph_tenant_id.text(),
        window._settings_view.graph_client_id.text(),
    ) == unsaved_graph_text
    window.close()


def test_report_test_does_not_persist_graph_editor_values(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    store = SettingsStore(paths.settings_file)
    store.save(_saved_settings())
    window = MainWindow(paths, store)
    window._settings_view.graph_tenant_id.setText(TENANT_B)
    window._settings_view.graph_client_id.setText(CLIENT_B)
    tested: list[AppSettings] = []
    window._report_controller.test_candidate = lambda settings: tested.append(settings)

    candidate = window._settings_view._candidate_settings()
    assert candidate is not None
    window._report_controller.test_candidate(candidate)

    assert store.load().graph_tenant_id == TENANT_A
    assert tested[-1].graph_tenant_id is None
    window.close()


def test_graph_save_persists_editor_values_and_reconfigures(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    store = SettingsStore(paths.settings_file)
    store.save(_saved_settings())
    window = MainWindow(paths, store)
    configured: list[GraphConfiguration] = []
    original_configure = window._graph_controller.configure

    def capture(configuration):
        configured.append(configuration)
        return original_configure(configuration)

    window._graph_controller.configure = capture
    window._settings_view.graph_tenant_id.setText(TENANT_B)
    window._settings_view.graph_client_id.setText(CLIENT_B)

    window._save_graph_settings(TENANT_B, CLIENT_B)

    persisted = store.load()
    assert persisted.graph_tenant_id == TENANT_B
    assert persisted.graph_client_id == CLIENT_B
    assert configured[-1] == GraphConfiguration(TENANT_B, CLIENT_B)
    window.close()


def test_graph_client_id_change_resets_session(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    service = GraphSessionService(GraphConfiguration(TENANT_A, CLIENT_A))
    service.configure(GraphConfiguration(TENANT_A, CLIENT_A))
    before = service.generation

    service.configure(GraphConfiguration(TENANT_A, CLIENT_B))

    assert service.generation > before
    assert service.session is None
    assert service.resolver is None


def test_graph_tenant_id_change_resets_session(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    service = GraphSessionService(GraphConfiguration(TENANT_A, CLIENT_A))
    service.configure(GraphConfiguration(TENANT_A, CLIENT_A))
    before = service.generation

    service.configure(GraphConfiguration(TENANT_B, CLIENT_A))

    assert service.generation > before
    assert service.session is None
