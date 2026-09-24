"""Application shell and navigation composition root."""

from __future__ import annotations

import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365 import __version__
from mono365.core.paths import AppPaths, get_app_paths
from mono365.core.settings import AppSettings, SettingsStore
from mono365.current_data.service import CurrentDataService
from mono365.graph.models import (
    GraphConfiguration,
    GraphConnection,
    GraphConnectionState,
)
from mono365.graph.session import GraphSessionService
from mono365.reports.models import (
    CurrentSnapshotCatalog,
    FreshnessState,
    ReportSourceState,
)
from mono365.reports.presentation import format_settings_scan_summary
from mono365.reports.service import CurrentSnapshotService
from mono365.ui.command_palette import CommandPalette
from mono365.ui.commands import Command, CommandRegistry
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.current_search import CurrentDataSearchDialog
from mono365.ui.graph_state import GraphStateController
from mono365.ui.report_state import ReportStateController
from mono365.ui.targets import TargetBasketDialog
from mono365.ui.views.access import AccessView
from mono365.ui.views.action_center import ActionCenterView
from mono365.ui.views.activity import ActivityView
from mono365.ui.views.devices import DevicesView
from mono365.ui.views.exchange import ExchangeView
from mono365.ui.views.groups import GroupsView
from mono365.ui.views.home import HomeView
from mono365.ui.views.identities import IdentitiesView
from mono365.ui.views.settings import SettingsView
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore


class MainWindow(QMainWindow):
    """Thin shell that coordinates independent section views."""

    def __init__(
        self,
        paths: AppPaths | None = None,
        settings_store: SettingsStore | None = None,
        settings: AppSettings | None = None,
        graph_service: GraphSessionService | None = None,
    ) -> None:
        super().__init__()
        self._paths = paths or get_app_paths()
        self._settings_store = settings_store or SettingsStore(
            self._paths.settings_file
        )
        self._settings = settings or self._load_settings()
        self._targets = TargetSelectionStore()
        self._graph_controller = GraphStateController(
            graph_service
            or GraphSessionService(self._graph_configuration(self._settings))
        )
        self._current_data_controller = CurrentDataController(CurrentDataService())
        self._home_view = HomeView()
        self._identities_view = IdentitiesView(
            self._current_data_controller,
            self._targets,
            self._graph_controller.service.resolutions,
            graph=self._graph_controller,
        )
        self._devices_view = DevicesView(
            self._current_data_controller,
            self._targets,
            self._graph_controller.service.resolutions,
            graph=self._graph_controller,
        )
        self._settings_view = SettingsView(self._paths, self._settings)
        self._report_controller = ReportStateController(
            CurrentSnapshotService(self._paths, self._settings)
        )

        self.setWindowTitle("Mono365")
        self.setMinimumSize(1050, 700)
        self.resize(1220, 780)

        self._stack = QStackedWidget()
        self._title = QLabel()
        self._title.setObjectName("PageTitle")
        self._navigation_buttons: dict[str, QPushButton] = {}
        self._view_indexes: dict[str, int] = {}
        self._commands = CommandRegistry()

        root = QWidget()
        root.setObjectName("AppRoot")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_sidebar())
        root_layout.addWidget(self._build_content(), 1)
        self.setCentralWidget(root)

        self._palette = CommandPalette(self._commands, self)
        self._current_search = CurrentDataSearchDialog(
            self._current_data_controller,
            self._targets,
            self,
        )
        shortcut_sequence = "Meta+K" if sys.platform == "darwin" else "Ctrl+K"
        self._palette_shortcut = QShortcut(QKeySequence(shortcut_sequence), self)
        self._palette_shortcut.activated.connect(self._palette.open)

        self._home_view.refresh_requested.connect(self._report_controller.refresh)
        self._settings_view.test_requested.connect(
            self._report_controller.test_candidate
        )
        self._settings_view.save_requested.connect(self._save_report_settings)
        self._settings_view.graph_save_requested.connect(self._save_graph_settings)
        self._settings_view.graph_connect_requested.connect(
            self._graph_controller.connect_graph
        )
        self._settings_view.graph_sign_out_requested.connect(
            self._graph_controller.sign_out
        )
        self._graph_controller.connection_changed.connect(
            self._update_graph_connection
        )
        self._graph_controller.operation_started.connect(
            self._graph_operation_started
        )
        self._graph_controller.operation_failed.connect(
            self._graph_operation_failed
        )
        self._report_controller.refresh_started.connect(
            lambda: self._home_view.set_refreshing(True)
        )
        self._report_controller.catalog_changed.connect(self._update_report_catalog)
        self._report_controller.refresh_failed.connect(self._report_refresh_failed)
        self._report_controller.candidate_test_started.connect(
            lambda: self._settings_view.set_candidate_testing(True)
        )
        self._report_controller.candidate_test_completed.connect(
            self._on_candidate_test_completed
        )
        self._report_controller.candidate_test_failed.connect(
            self._on_candidate_test_failed
        )
        self._commands.register(
            Command(
                command_id="reports.refresh",
                label="Refresh report source",
                handler=self._report_controller.refresh,
                keywords=("reports", "snapshots", "scan"),
            )
        )
        self._commands.register(
            Command(
                command_id="current_data.search",
                label="Search current users and devices",
                handler=self._current_search.open,
                keywords=("smart search", "users", "devices", "serial", "upn"),
            )
        )
        self._commands.register(
            Command(
                command_id="targets.open",
                label="Open Targets",
                handler=self._open_targets,
                keywords=("selected mode", "basket"),
            )
        )
        self._targets.subscribe(self._targets_changed)

        self.navigate_to("home")
        self._update_graph_connection(self._graph_controller.service.connection)
        QTimer.singleShot(0, self._report_controller.refresh)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(214)

        brand = QLabel("Mono365")
        brand.setObjectName("Brand")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 20, 14, 16)
        layout.setSpacing(3)
        layout.addWidget(brand)
        layout.addSpacing(20)

        primary = (
            ("home", "Home", self._home_view),
            ("identities", "Identities", self._identities_view),
            ("groups", "Groups", GroupsView()),
            ("devices", "Devices", self._devices_view),
            ("access", "Access", AccessView()),
            ("exchange", "Exchange", ExchangeView()),
        )
        secondary = (
            ("action_center", "Action Center", ActionCenterView()),
            ("activity", "Activity", ActivityView()),
            ("settings", "Settings", self._settings_view),
        )

        for key, label, factory in primary:
            layout.addWidget(self._add_section(key, label, factory))

        separator = QFrame()
        separator.setObjectName("NavSeparator")
        separator.setFrameShape(QFrame.Shape.HLine)
        layout.addSpacing(8)
        layout.addWidget(separator)
        layout.addSpacing(8)

        for key, label, factory in secondary:
            layout.addWidget(self._add_section(key, label, factory))

        layout.addStretch()
        version = QLabel(f"Version {__version__}")
        version.setObjectName("Muted")
        layout.addWidget(version)
        return sidebar

    def _add_section(
        self,
        key: str,
        label: str,
        view: QWidget,
    ) -> QPushButton:
        index = self._stack.addWidget(view)
        self._view_indexes[key] = index

        button = QPushButton(label)
        button.setObjectName("NavigationButton")
        button.setCheckable(True)
        button.clicked.connect(lambda _checked=False, section=key: self.navigate_to(section))
        self._navigation_buttons[key] = button

        self._commands.register(
            Command(
                command_id=f"navigate.{key}",
                label=f"Go to {label}",
                handler=lambda section=key: self.navigate_to(section),
                keywords=("navigation", label),
            )
        )
        return button

    def _build_content(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(self._stack, 1)
        return content

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(72)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(26, 0, 24, 0)
        layout.setSpacing(18)
        layout.addWidget(self._title)
        layout.addStretch()

        self._tenant_status = QLabel("Tenant: Not configured")
        self._tenant_status.setObjectName("StatusText")
        layout.addWidget(self._tenant_status)
        self._graph_status = QLabel("Graph: Disconnected")
        self._graph_status.setObjectName("StatusText")
        layout.addWidget(self._graph_status)

        self._report_status = QLabel("Reports: Not configured")
        self._report_status.setObjectName("StatusText")
        layout.addWidget(self._report_status)

        search_button = QPushButton("Search")
        search_button.setToolTip("Search current users and devices")
        search_button.clicked.connect(self._open_current_search)
        layout.addWidget(search_button)
        self._targets_button = QPushButton("Targets: 0")
        self._targets_button.clicked.connect(self._open_targets)
        layout.addWidget(self._targets_button)

        palette_button = QPushButton("⌘K" if sys.platform == "darwin" else "Ctrl+K")
        palette_button.setToolTip("Open command palette")
        palette_button.clicked.connect(self._open_palette)
        layout.addWidget(palette_button)
        return header

    def _open_palette(self, _checked: bool = False) -> None:
        self._palette.open()

    def navigate_to(self, section: str) -> None:
        if section not in self._view_indexes:
            raise KeyError(f"Unknown section: {section}")

        self._stack.setCurrentIndex(self._view_indexes[section])
        for key, button in self._navigation_buttons.items():
            button.setChecked(key == section)
        self._title.setText(self._navigation_buttons[section].text())
        if section == "identities":
            self._current_data_controller.load_users()
        elif section == "devices":
            self._current_data_controller.load_devices()

    def _load_settings(self) -> AppSettings:
        try:
            return self._settings_store.load()
        except RuntimeError:
            return AppSettings()

    def _save_report_settings(self, candidate: AppSettings) -> None:
        settings = AppSettings(
            report_source_mode=candidate.report_source_mode,
            external_report_source=candidate.external_report_source,
            confirm_destructive_actions=self._settings.confirm_destructive_actions,
            graph_tenant_id=self._settings.graph_tenant_id,
            graph_client_id=self._settings.graph_client_id,
        )
        try:
            self._settings_store.save(settings)
        except OSError as error:
            self._settings_view.show_catalog_result(
                f"Could not save settings: {error}"
            )
            return
        self._settings = settings
        self._settings_view.set_report_source(settings)
        self._report_controller.configure(settings)

    def _save_graph_settings(self, tenant_id: str, client_id: str) -> None:
        try:
            configuration = GraphConfiguration(tenant_id, client_id)
        except ValueError as error:
            self._settings_view.graph_status.setText(str(error))
            return
        updated = AppSettings(
            report_source_mode=self._settings.report_source_mode,
            external_report_source=self._settings.external_report_source,
            confirm_destructive_actions=self._settings.confirm_destructive_actions,
            graph_tenant_id=configuration.tenant_id,
            graph_client_id=configuration.client_id,
        )
        try:
            self._settings_store.save(updated)
        except OSError as error:
            self._settings_view.graph_status.setText(
                f"Could not save Graph configuration: {error}"
            )
            return
        self._settings = updated
        self._settings_view.set_settings(updated)
        self._graph_controller.configure(configuration)

    @staticmethod
    def _graph_configuration(settings: AppSettings) -> GraphConfiguration | None:
        if not settings.graph_tenant_id or not settings.graph_client_id:
            return None
        try:
            return GraphConfiguration(
                settings.graph_tenant_id,
                settings.graph_client_id,
            )
        except ValueError:
            return None

    def _update_graph_connection(self, connection: GraphConnection) -> None:
        self._settings_view.update_graph_connection(connection)
        self._home_view.update_graph_connection(connection)
        session = connection.session
        self._tenant_status.setText(
            "Tenant: configured"
            if connection.configured_tenant_id
            else "Tenant: Not configured"
        )
        labels = {
            GraphConnectionState.NOT_CONFIGURED: "Not configured",
            GraphConnectionState.DISCONNECTED: "Disconnected",
            GraphConnectionState.CONNECTING: "Connecting",
            GraphConnectionState.CONNECTED: "Connected",
            GraphConnectionState.PERMISSION_LIMITED: "Permission limited",
            GraphConnectionState.WRONG_TENANT: "Wrong tenant",
            GraphConnectionState.ERROR: "Error",
        }
        graph_text = labels[connection.state]
        if session and session.operator:
            username = (
                session.operator.user_principal_name
                or session.operator.display_name
            )
            if username:
                graph_text = f"{graph_text} · {username}"
        self._graph_status.setText(f"Graph: {graph_text}")

    def _graph_operation_started(self, operation: str) -> None:
        if operation == "connect":
            self._settings_view.set_graph_connecting(True)
            self._graph_status.setText("Graph: Connecting")

    def _graph_operation_failed(self, operation: str, message: str) -> None:
        if operation == "connect":
            self._settings_view.set_graph_connecting(False)
            self._settings_view.graph_status.setText(message)
            self._graph_status.setText("Graph: Error")

    def _update_report_catalog(self, catalog: CurrentSnapshotCatalog) -> None:
        self._home_view.update_catalog(catalog)
        changed_families = self._current_data_controller.update_catalog(catalog)
        if catalog.source_state is ReportSourceState.NOT_CONFIGURED:
            summary = "Reports: Not configured"
        elif catalog.source_state is ReportSourceState.UNAVAILABLE:
            summary = "Reports: Source unavailable"
        elif catalog.family_count == 0:
            summary = "Reports: No data"
        else:
            freshness = catalog.freshness(now=catalog.scanned_at)
            freshness_label = {
                FreshnessState.NO_DATA: "No data",
                FreshnessState.FRESH: "Fresh",
                FreshnessState.AGING: "Aging",
                FreshnessState.STALE: "Stale",
            }[freshness]
            summary = f"Reports: {catalog.family_count} families · {freshness_label}"
        self._report_status.setText(summary)

        self._settings_view.show_catalog_result(
            f"Active source updated · {format_settings_scan_summary(catalog)}"
        )
        if changed_families:
            current_section = self._stack.currentIndex()
            if current_section == self._view_indexes.get("identities"):
                self._current_data_controller.load_users()
            elif current_section == self._view_indexes.get("devices"):
                self._current_data_controller.load_devices()

    def _on_candidate_test_completed(self, catalog: CurrentSnapshotCatalog) -> None:
        self._settings_view.set_candidate_testing(False)
        self._settings_view.show_catalog_result(format_settings_scan_summary(catalog))

    def _on_candidate_test_failed(self, message: str) -> None:
        self._settings_view.set_candidate_testing(False)
        self._settings_view.show_catalog_result(f"Test failed · {message}")

    def _report_refresh_failed(self, message: str) -> None:
        self._home_view.set_refreshing(False)
        self._report_status.setText("Reports: Source unavailable")
        self._settings_view.show_catalog_result(f"Active refresh failed · {message}")

    def _open_current_search(self, _checked: bool = False) -> None:
        self._current_search.open()

    def _open_targets(self, _checked: bool = False) -> None:
        TargetBasketDialog(
            self._targets,
            self,
            graph=self._graph_controller,
        ).exec()

    def _targets_changed(self, targets: tuple[TargetIdentity, ...]) -> None:
        if hasattr(self, "_targets_button"):
            self._targets_button.setText(f"Targets: {len(targets)}")
