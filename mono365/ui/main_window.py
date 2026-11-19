"""Application shell and navigation composition root."""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365 import __version__
from mono365.core.deployment import (
    DeploymentConfig,
    DeploymentConfigStore,
    deployment_identity,
    graph_configuration_from,
    tenant_header_label,
)
from mono365.graph.auth_mode import GraphAuthMode
from mono365.core.paths import AppPaths, get_app_paths
from mono365.core.settings import AppSettings, SettingsStore
from mono365.current_data.service import CurrentDataService
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.graph.session import GraphSessionService
from mono365.reports.models import (
    CurrentSnapshotCatalog,
    FreshnessState,
    ReportSourceState,
)
from mono365.reports.presentation import format_settings_scan_summary
from mono365.reports.service import CurrentSnapshotService
from mono365.actions.audit import ActionAuditStore
from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DELETE_USERS,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_DISABLE_USERS,
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
    STUDIO_DL_MEMBERSHIP_ACTION_IDS,
    STUDIO_EXCHANGE_ACTION_IDS,
)
from mono365.graph.capabilities import GraphCapability
from mono365.actions.plan import ActionStatus

_STUDIO_RELEASE_PLAN_STATUSES = frozenset(
    {
        ActionStatus.PREVIEW_READY,
        ActionStatus.SUCCEEDED,
        ActionStatus.PARTIAL,
        ActionStatus.UNCERTAIN,
        ActionStatus.FAILED,
    }
)
from mono365.ui.action_state import ActionFlowController
from mono365.ui.action_workflow import ActionConfirmDialog, ActionTargetChooserDialog, inform_action_blocked
from mono365.ui.command_palette import CommandPalette
from mono365.ui.commands import Command, CommandRegistry
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.current_search import CurrentDataSearchDialog
from mono365.ui.deployment_setup import DeploymentSetupDialog
from mono365.ui.teams_integration_state import TeamsIntegrationController
from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_sharing_authorization_store import (
    default_tap_sharing_authorization_store,
)
from mono365.ui.teams_tap_cleanup_panel import (
    TapCleanupManagementController,
    TeamsTapCleanupPanel,
)
from mono365.ui.teams_tap_sharing_settings_panel import TeamsTapSharingSettingsPanel
from mono365.ui.tap_cleanup_registration import TapCleanupRegistrationNotifier
from mono365.ui.tap_cleanup_scheduler import TapCleanupScheduler
from mono365.ui.graph_state import GraphStateController
from mono365.ui.theme import COLORS
from mono365.ui.widgets import BrandMark, ElidingLabel, NavItem, StatusChip

_NAV_ICONS = {
    "home": ("house", COLORS["muted"]),
    "identities": ("user", COLORS["muted"]),
    "access": ("key", COLORS["muted"]),
    "devices": ("laptop", COLORS["muted"]),
    "exchange": ("envelope-simple", COLORS["muted"]),
    "tools": ("wrench", COLORS["muted"]),
    "action_center": ("clipboard-text", COLORS["muted"]),
    "activity": ("clock", COLORS["muted"]),
    "settings": ("gear", COLORS["muted"]),
}
from mono365.ui.exchange_state import ExchangeStateController
from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.models import ExchangeSessionStatus
from mono365.ui.report_state import ReportStateController
from mono365.ui.targets import TargetBasketDialog
from mono365.ui.access_package_management_state import AccessPackageManagementController
from mono365.ui.autopilot_assignment_state import AutopilotAssignmentController
from mono365.ui.autopilot_cleanup_state import AutopilotCleanupController
from mono365.ui.intune_cleanup_state import IntuneCleanupController
from mono365.ui.views.access import AccessView
from mono365.ui.views.action_center import ActionCenterView
from mono365.ui.views.activity import ActivityView
from mono365.ui.group_compare_state import GroupCompareController
from mono365.ui.group_management_state import GroupSearchController
from mono365.ui.role_compare_state import EntraRoleCompareController
from mono365.ui.device_resolver_state import DeviceResolverController
from mono365.ui.exchange_delegate_search_state import ExchangeDelegateSearchController
from mono365.ui.exchange_distribution_group_search_state import (
    ExchangeDistributionGroupSearchController,
)
from mono365.ui.distribution_list_membership_studio import (
    DistributionListMembershipReviewRequest,
    DistributionListMembershipStudio,
)
from mono365.ui.exchange_permission_studio import ExchangePermissionStudio
from mono365.actions.shared_mailbox_delegation import ExchangeDelegationResourceKind
from mono365.ui.upn_resolver_state import UpnResolverController
from mono365.ui.views.tools import ToolsView
from mono365.ui.views.devices import DevicesView
from mono365.ui.views.exchange import ExchangeView
from mono365.ui.asset_handover_studio import AssetHandoverStudio
from mono365.asset_handover.store import AssetHandoverStore
from mono365.asset_handover.service import AssetHandoverService
from mono365.ui.views.groups import GroupsView
from mono365.ui.views.home import HomeView
from mono365.ui.views.identities import IdentitiesView
from mono365.ui.views.settings import SettingsView
from mono365.ui.workflow_lifecycle import (
    can_release_action_plan,
    fresh_entry_allowed,
    plan_is_terminal,
)
from mono365.ui.workflow_routing import (
    IDENTITY_PRODUCTION_ACTION_IDS,
    workflow_origin_section,
)
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore


class MainWindow(QMainWindow):
    """Thin shell that coordinates independent section views."""

    def __init__(
        self,
        paths: AppPaths | None = None,
        settings_store: SettingsStore | None = None,
        settings: AppSettings | None = None,
        deployment_store: DeploymentConfigStore | None = None,
        graph_service: GraphSessionService | None = None,
    ) -> None:
        super().__init__()
        self._paths = paths or get_app_paths()
        self._settings_store = settings_store or SettingsStore(
            self._paths.settings_file
        )
        self._deployment_store = deployment_store or DeploymentConfigStore(
            self._paths.deployment_file
        )
        from mono365.core.teams_export_deployment import TeamsExportDeploymentConfigStore

        self._teams_export_store = TeamsExportDeploymentConfigStore(
            self._paths.teams_export_deployment_file
        )
        self._settings = settings or self._load_settings()
        self._deployment = self._load_deployment()
        self._targets = TargetSelectionStore()
        graph_service = graph_service or GraphSessionService(
            graph_configuration_from(self._deployment)
        )
        self._graph_controller = GraphStateController(graph_service)
        self._tap_cleanup_store = TapMessageCleanupStore(
            self._paths.teams_tap_cleanup_file
        )
        self._tap_cleanup_registration = TapCleanupRegistrationNotifier(self)
        self._tap_cleanup_scheduler = TapCleanupScheduler(
            graph_service,
            store=self._tap_cleanup_store,
            parent=self,
        )
        self._tap_cleanup_registration.schedule_registered.connect(
            self._tap_cleanup_scheduler.on_schedule_registered
        )
        self._tap_cleanup_management = TapCleanupManagementController(
            graph_service,
            store=self._tap_cleanup_store,
        )
        self._teams_cleanup_panel = TeamsTapCleanupPanel(self._tap_cleanup_management)
        self._tap_sharing_authorization_store = default_tap_sharing_authorization_store()
        self._teams_tap_sharing_panel = TeamsTapSharingSettingsPanel(
            self._tap_sharing_authorization_store
        )
        self._tap_cleanup_scheduler.records_changed.connect(
            self._tap_cleanup_management.refresh_records
        )
        self._exchange_service = ExchangeSessionService()
        self._exchange_controller = ExchangeStateController(self._exchange_service)
        self._audit_store = ActionAuditStore(self._paths.activity_audit_file)
        self._action_flow = ActionFlowController(
            graph_service,
            self._audit_store,
            exchange_service=self._exchange_service,
        )
        self._action_center_view = ActionCenterView()
        self._activity_view = ActivityView(self._audit_store)
        self._current_data_controller = CurrentDataController(CurrentDataService())
        self._home_view = HomeView()
        self._identities_view = IdentitiesView(
            self._current_data_controller,
            self._targets,
            self._graph_controller.service.resolutions,
            graph=self._graph_controller,
        )
        self._group_compare = GroupCompareController(graph_service)
        self._group_search = GroupSearchController(
            graph_service,
            exchange_executable=self._exchange_executable_for_graph_tenant,
        )
        self._access_view = AccessView()
        self._access_upn_resolver = UpnResolverController(graph_service)
        self._access_packages_upn_resolver = UpnResolverController(graph_service)
        self._access_packages_controller = AccessPackageManagementController(
            graph_service
        )
        self._access_view.manage_group_memberships_view.bind_services(
            graph_service,
            self._group_search,
            user_resolver=self._access_upn_resolver,
        )
        self._access_view.manage_access_packages_view.bind_services(
            graph_service,
            self._access_packages_controller,
            user_resolver=self._access_packages_upn_resolver,
        )
        self._access_view.manage_group_memberships_view.review_prepare_requested.connect(
            self._handle_manage_group_memberships_prepare,
        )
        self._access_view.manage_group_memberships_view.user_selection_changed.connect(
            self._on_manage_membership_users_changed,
        )
        self._access_view.manage_access_packages_view.review_prepare_requested.connect(
            self._handle_manage_access_packages_prepare,
        )
        self._access_view.manage_access_packages_view.user_selection_changed.connect(
            self._on_manage_access_packages_users_changed,
        )
        self._access_view.manage_access_packages_view.package_selection_changed.connect(
            self._on_manage_access_packages_selection_changed,
        )
        self._role_compare = EntraRoleCompareController(graph_service)
        self._upn_resolver = UpnResolverController(graph_service)
        self._device_resolver = DeviceResolverController(graph_service)
        self._tools_view = ToolsView()
        self._tools_view.resolve_upns_view.bind_services(self._upn_resolver)
        self._tools_view.resolve_devices_view.bind_services(self._device_resolver)
        self._tools_view.tap_revoke_view.bind_graph(
            self._graph_controller,
            cleanup_store=self._tap_cleanup_store,
        )
        self._tools_view.tap_management_view.bind_graph(
            self._graph_controller,
            cleanup_store=self._tap_cleanup_store,
        )
        self._tools_view.teams_chat_export_view.bind_graph(self._graph_controller)
        self._tools_view.teams_chat_export_view.set_audit_store(self._audit_store)
        self._tools_view.teams_chat_export_view.deployment_setup_requested.connect(
            self._open_deployment_setup
        )
        self._apply_teams_chat_export_runtime_context()
        self._tools_view.tap_management_view.open_revoke_tap_requested.connect(
            self._open_revoke_tap_from_dashboard
        )
        self._tools_view.tap_management_view.open_create_tap_requested.connect(
            lambda: self._start_action(ACTION_CREATE_TAP)
        )
        self._tools_view.set_leave_resolve_upns_hook(self._leave_resolve_upns_tool)
        self._tools_view.set_leave_resolve_devices_hook(
            self._leave_resolve_devices_tool
        )
        self._tools_view.compare_groups_view.bind_services(
            graph_service,
            self._group_compare,
        )
        self._tools_view.compare_groups_view.set_assisted_resolver(
            lambda slot, token: self._open_compare_assisted(slot, token, self._group_compare)
        )
        self._tools_view.compare_entra_roles_view.bind_services(
            graph_service,
            self._role_compare,
        )
        self._tools_view.compare_entra_roles_view.set_assisted_resolver(
            lambda slot, token: self._open_compare_assisted(slot, token, self._role_compare)
        )
        self._tools_view.compare_groups_view.copy_prepare_requested.connect(
            self._handle_compare_copy_prepare
        )
        self._compare_assisted_slot = 1
        self._devices_view = DevicesView(
            self._current_data_controller,
            self._targets,
            self._graph_controller.service.resolutions,
            graph=self._graph_controller,
        )
        self._autopilot_assignment_controller = AutopilotAssignmentController(
            graph_service
        )
        self._devices_view.autopilot_assignment_view.bind_services(
            self._autopilot_assignment_controller
        )
        self._autopilot_cleanup_controller = AutopilotCleanupController(graph_service)
        self._intune_cleanup_controller = IntuneCleanupController(graph_service)
        self._devices_view.autopilot_cleanup_view.bind_services(
            self._autopilot_cleanup_controller
        )
        self._devices_view.autopilot_cleanup_view.review_requested.connect(
            self._review_autopilot_deregistration
        )
        self._devices_view.intune_cleanup_view.bind_services(
            self._intune_cleanup_controller
        )
        self._devices_view.intune_cleanup_view.review_requested.connect(
            self._review_intune_device_delete
        )
        self._devices_view.asset_handover_requested.connect(self._open_asset_handover)
        self._exchange_view = ExchangeView()
        self._exchange_upn_resolver = UpnResolverController(graph_service)
        self._exchange_delegate_search = ExchangeDelegateSearchController(
            self._exchange_service,
            graph_service,
        )
        self._exchange_group_search = ExchangeDistributionGroupSearchController(
            self._exchange_service,
        )
        self._dl_add_group_search = ExchangeDistributionGroupSearchController(
            self._exchange_service,
        )
        self._dl_remove_group_search = ExchangeDistributionGroupSearchController(
            self._exchange_service,
        )
        self._exchange_view.shared_mailbox_permissions_view.bind_services(
            graph_service,
            self._exchange_service,
            self._exchange_upn_resolver,
            self._exchange_delegate_search,
        )
        self._exchange_view.shared_mailbox_permissions_view.review_requested.connect(
            self._review_shared_mailbox_permissions
        )
        self._pending_review_action_id: str | None = None
        self._exchange_studio_prepare_pending = False
        self._exchange_studio_operation_id: str | None = None
        self._exchange_studio = ExchangePermissionStudio(parent=self)
        self._exchange_studio.bind_services(
            graph_service,
            self._exchange_service,
            self._exchange_upn_resolver,
            self._exchange_delegate_search,
        )
        self._exchange_studio.bind_group_search(self._exchange_group_search)
        self._exchange_studio.review_requested.connect(
            self._studio_review_exchange_permissions
        )
        self._exchange_studio.execute_requested.connect(self._execute_exchange_studio)
        self._exchange_studio.close_to_exchange.connect(
            lambda: self.navigate_to("exchange")
        )
        self._exchange_studio.workflow_closed.connect(
            self._on_exchange_studio_workflow_closed
        )
        self._exchange_studio.exchange_connect_requested.connect(
            self._handle_exchange_connect
        )
        self._dl_membership_studio_prepare_pending = False
        self._dl_membership_studio_operation_id: str | None = None
        self._dl_membership_studio = DistributionListMembershipStudio(parent=self)
        self._dl_membership_studio.bind_services(
            graph_service,
            self._exchange_service,
            self._exchange_upn_resolver,
            self._exchange_delegate_search,
        )
        self._dl_membership_studio.bind_group_search(
            self._dl_add_group_search,
            self._dl_remove_group_search,
        )
        self._dl_membership_studio.review_requested.connect(
            self._studio_review_distribution_list_members
        )
        self._dl_membership_studio.execute_requested.connect(
            self._execute_dl_membership_studio
        )
        self._dl_membership_studio.close_to_exchange.connect(
            lambda: self.navigate_to("exchange")
        )
        self._dl_membership_studio.workflow_closed.connect(
            self._on_dl_membership_studio_workflow_closed
        )
        self._dl_membership_studio.exchange_connect_requested.connect(
            self._handle_exchange_connect
        )
        self._exchange_view.studio_requested.connect(
            self._open_exchange_permission_studio
        )
        self._exchange_view.distribution_list_studio_requested.connect(
            self._open_distribution_list_membership_studio
        )
        self._settings_view = SettingsView(
            self._paths,
            self._settings,
            teams_cleanup_panel=self._teams_cleanup_panel,
            teams_tap_sharing_panel=self._teams_tap_sharing_panel,
        )
        self._report_controller = ReportStateController(
            CurrentSnapshotService(self._paths, self._settings)
        )

        self.setWindowTitle("Mono365")
        self.setMinimumSize(1050, 700)
        self.resize(1220, 780)

        self._stack = QStackedWidget()
        self._title = ElidingLabel()
        self._title.setObjectName("Muted")
        self._navigation_buttons: dict[str, QPushButton] = {}
        self._view_indexes: dict[str, int] = {}
        self._section_titles: dict[str, str] = {}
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

        self._home_view.revoke_sessions_requested.connect(
            lambda: self._start_action(ACTION_REVOKE_SESSIONS)
        )
        self._home_view.disable_users_requested.connect(
            lambda: self._start_action(ACTION_DISABLE_USERS)
        )
        self._home_view.reset_password_requested.connect(
            lambda: self._start_action(ACTION_RESET_PASSWORD)
        )
        self._home_view.create_tap_requested.connect(
            lambda: self._start_action(ACTION_CREATE_TAP)
        )
        self._home_view.offboard_users_requested.connect(
            lambda: self._start_action(ACTION_OFFBOARD_USERS)
        )
        self._home_view.open_identity_requested.connect(
            lambda: self.navigate_to("identities")
        )
        self._home_view.open_access_requested.connect(
            lambda: self.navigate_to("access")
        )
        self._access_view.workflow_open_requested.connect(self._on_access_workflow_open)
        self._access_view.nested_context_changed.connect(
            lambda: self._sync_breadcrumb("access")
        )
        self._devices_view.workflow_open_requested.connect(self._on_devices_workflow_open)
        self._devices_view.nested_context_changed.connect(
            lambda: self._sync_breadcrumb("devices")
        )
        self._tools_view.nested_context_changed.connect(
            lambda: self._sync_breadcrumb("tools")
        )
        self._exchange_view.nested_context_changed.connect(
            lambda: self._sync_breadcrumb("exchange")
        )
        self._home_view.open_devices_requested.connect(
            lambda: self.navigate_to("devices")
        )
        self._home_view.open_tools_requested.connect(
            lambda: self.navigate_to("tools")
        )
        self._home_view.open_exchange_requested.connect(
            lambda: self.navigate_to("exchange")
        )
        self._commands.register(
            Command(
                command_id="tools.resolve_upns",
                label="Resolve UPNs",
                handler=self._open_resolve_upns_tool,
                keywords=("tools", "upn", "jira", "names", "users", "clipboard", "resolve"),
            )
        )
        self._commands.register(
            Command(
                command_id="tools.resolve_devices",
                label="Resolve Devices / Serials",
                handler=self._open_resolve_devices_tool,
                keywords=(
                    "tools",
                    "serial",
                    "device",
                    "intune",
                    "autopilot",
                    "managed",
                    "upn",
                    "jira",
                    "resolve",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="tools.tap_management",
                label="TAP Management dashboard",
                handler=self._open_tap_management_tool,
                keywords=("tools", "tap", "management", "dashboard", "cleanup", "teams"),
            )
        )
        self._commands.register(
            Command(
                command_id="tools.export_teams_chats",
                label="Export Teams Chats",
                handler=self._open_teams_chat_export_tool,
                keywords=(
                    "tools",
                    "teams",
                    "chat",
                    "export",
                    "messages",
                    "compliance",
                    "ediscovery",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="tools.revoke_tap",
                label="Revoke Temporary Access Pass",
                handler=self._open_revoke_tap_tool,
                keywords=("tools", "tap", "temporary", "access", "pass", "revoke"),
            )
        )
        self._commands.register(
            Command(
                command_id="tools.compare_entra_roles",
                label="Compare Entra Roles",
                handler=self._open_compare_entra_roles_tool,
                keywords=(
                    "tools",
                    "roles",
                    "entra",
                    "pim",
                    "privileged",
                    "compare",
                    "administrator",
                ),
            )
        )
        self._identities_view.action_requested.connect(self._on_identity_action)
        self._action_center_view.set_execute_handler(self._confirm_and_execute)
        self._action_center_view.set_resolve_handler(self._open_assisted_resolution)
        self._action_center_view.new_action_requested.connect(
            self._on_action_center_new_action
        )
        self._assisted_dialog = None
        self._pending_assisted_token = None
        self._assisted_apply_pending = False
        self._assisted_search_generation = 0
        self._assisted_search_tenant_id = ""
        self._action_flow.assisted_search_completed.connect(
            self._assisted_search_completed
        )
        self._action_flow.assisted_search_failed.connect(
            self._assisted_search_failed
        )
        self._action_flow.plan_changed.connect(self._action_plan_changed)
        self._action_flow.preflight_changed.connect(self._action_preflight_changed)
        self._action_flow.offboarding_discovery_completed.connect(
            self._offboarding_discovery_ready
        )
        self._action_flow.preparation_started.connect(self._action_preparation_started)
        self._action_flow.preparation_failed.connect(self._action_preparation_failed)
        self._action_flow.busy_changed.connect(self._action_busy_changed)
        self._action_flow.execution_completed.connect(self._action_execution_done)
        self._action_flow.execution_failed.connect(self._action_execution_failed)
        self._action_flow.audit_warning.connect(self._action_audit_warning)
        self._home_view.refresh_requested.connect(self._report_controller.refresh)
        self._settings_view.test_requested.connect(
            self._report_controller.test_candidate
        )
        self._settings_view.save_requested.connect(self._save_report_settings)
        self._settings_view.deployment_setup_requested.connect(
            self._open_deployment_setup
        )
        self._settings_view.teams_integration_test_requested.connect(
            self._open_teams_integration_test
        )
        self._settings_view.graph_connect_requested.connect(
            self._graph_controller.connect_graph
        )
        self._settings_view.graph_sign_out_requested.connect(
            self._handle_graph_sign_out
        )
        self._settings_view.exchange_connect_requested.connect(
            self._handle_exchange_connect
        )
        self._settings_view.exchange_disconnect_requested.connect(
            self._exchange_controller.disconnect_exchange
        )
        self._exchange_controller.state_changed.connect(self._refresh_exchange_settings)
        self._exchange_controller.state_changed.connect(
            self._sync_manage_group_exchange_binding
        )
        self._exchange_controller.state_changed.connect(
            self._sync_exchange_permission_binding
        )
        self._exchange_controller.operation_started.connect(
            self._handle_exchange_operation_started
        )
        self._exchange_controller.operation_failed.connect(
            self._handle_exchange_operation_failed
        )
        self._graph_controller.connection_changed.connect(
            self._handle_graph_connection_for_exchange
        )
        self._settings_view.set_deployment(self._deployment)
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
        self._commands.register(
            Command(
                command_id="action.revoke_sessions",
                label="Revoke user sessions",
                handler=lambda: self._start_action(ACTION_REVOKE_SESSIONS),
                keywords=("identity", "sessions", "revoke"),
            )
        )
        self._commands.register(
            Command(
                command_id="action.disable_users",
                label="Disable users",
                handler=lambda: self._start_action(ACTION_DISABLE_USERS),
                keywords=("identity", "disable", "users"),
            )
        )
        self._commands.register(
            Command(
                command_id="action.reset_password",
                label="Reset password",
                handler=lambda: self._start_action(ACTION_RESET_PASSWORD),
                keywords=("identity", "password", "reset"),
            )
        )
        self._commands.register(
            Command(
                command_id="action.create_tap",
                label="Temporary Access Pass",
                handler=lambda: self._start_action(ACTION_CREATE_TAP),
                keywords=("identity", "tap", "temporary access pass"),
            )
        )
        self._commands.register(
            Command(
                command_id="access.manage_group_memberships",
                label="Manage group memberships",
                handler=self._open_manage_group_memberships,
                keywords=("access", "groups", "membership", "add", "remove"),
            )
        )
        self._commands.register(
            Command(
                command_id="access.manage_access_packages",
                label="Manage Access Packages",
                handler=self._open_manage_access_packages,
                keywords=(
                    "access",
                    "package",
                    "entitlement",
                    "governance",
                    "assign",
                    "remove",
                    "policy",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="devices.autopilot_assignment",
                label="Autopilot Assignment",
                handler=self._open_autopilot_assignment,
                keywords=(
                    "device",
                    "autopilot",
                    "assign",
                    "assigned user",
                    "intune",
                    "serial",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="devices.autopilot_cleanup",
                label="Autopilot device cleanup",
                handler=self._open_autopilot_cleanup,
                keywords=(
                    "device",
                    "autopilot",
                    "cleanup",
                    "deregister",
                    "serial",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="devices.intune_cleanup",
                label="Intune device cleanup",
                handler=self._open_intune_cleanup,
                keywords=(
                    "device",
                    "intune",
                    "cleanup",
                    "delete",
                    "retire",
                    "wipe",
                    "serial",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="devices.asset_handover",
                label="Asset Handover",
                handler=self._open_asset_handover,
                keywords=(
                    "device",
                    "asset",
                    "handover",
                    "supply",
                    "return",
                    "custody",
                    "pdf",
                    "signature",
                ),
            )
        )
        self._commands.register(
            Command(
                command_id="action.offboard_users",
                label="Offboard users",
                handler=lambda: self._start_action(ACTION_OFFBOARD_USERS),
                keywords=("identity", "offboard", "disable", "revoke"),
            )
        )
        self._targets.subscribe(self._targets_changed)

        self.navigate_to("home")
        self._update_graph_connection(self._graph_controller.service.connection)
        QTimer.singleShot(0, self._report_controller.refresh)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(232)

        brand_icon = BrandMark()
        brand_title = QLabel("Mono365")
        brand_title.setObjectName("Brand")
        brand_subtitle = QLabel("Operator Console")
        brand_subtitle.setObjectName("BrandSubtitle")
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        brand_text.addWidget(brand_title)
        brand_text.addWidget(brand_subtitle)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(8, 4, 8, 0)
        brand_row.setSpacing(10)
        brand_row.addWidget(brand_icon)
        brand_row.addLayout(brand_text, 1)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 16, 12, 12)
        layout.setSpacing(3)
        layout.addLayout(brand_row)
        layout.addSpacing(16)

        primary = (
            ("home", "Home", self._home_view),
            ("identities", "Identity", self._identities_view),
            ("access", "Access", self._access_view),
            ("devices", "Devices & Assets", self._devices_view),
            ("exchange", "Exchange", self._exchange_view),
            ("tools", "Tools", self._tools_view),
        )
        secondary = (
            ("action_center", "Action Center", self._action_center_view),
            ("activity", "Activity", self._activity_view),
            ("settings", "Settings", self._settings_view),
        )
        # Groups administration is not implemented; keep the stack page for internal
        # use only (no command-palette entry).
        for key, label, view in (("groups", "Groups", GroupsView()),):
            index = self._stack.addWidget(view)
            self._view_indexes[key] = index
            self._section_titles[key] = label

        workflows = QLabel("WORKFLOWS")
        workflows.setObjectName("NavSectionLabel")
        layout.addWidget(workflows)
        for key, label, factory in primary:
            layout.addWidget(self._add_section(key, label, factory))

        separator = QFrame()
        separator.setObjectName("NavSeparator")
        separator.setFrameShape(QFrame.Shape.HLine)
        layout.addSpacing(8)
        layout.addWidget(separator)
        layout.addSpacing(8)

        operations = QLabel("OPERATIONS")
        operations.setObjectName("NavSectionLabel")
        layout.addWidget(operations)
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
        self._section_titles[key] = label

        icon_name, icon_color = _NAV_ICONS[key]
        button = NavItem(label, icon_name=icon_name, icon_color=icon_color)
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
        header.setFixedHeight(52)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 0, 16, 0)
        layout.setSpacing(8)
        self._title.hide()
        self._header_spacer = QWidget()
        self._header_spacer.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        layout.addWidget(self._title, 1)
        layout.addWidget(self._header_spacer, 1)

        self._tenant_status = StatusChip("Tenant: Not configured", tone="idle", max_width=210)
        layout.addWidget(self._tenant_status)
        self._graph_status = StatusChip("Graph: Disconnected", tone="idle", max_width=240)
        layout.addWidget(self._graph_status)
        self._report_status = StatusChip("Reports: Not configured", tone="idle", max_width=180)
        layout.addWidget(self._report_status)

        search_button = QPushButton("Search")
        search_button.setObjectName("HeaderButton")
        search_button.setToolTip("Search current users and devices")
        search_button.clicked.connect(self._open_current_search)
        layout.addWidget(search_button)
        self._targets_button = QPushButton("Targets: 0")
        self._targets_button.setObjectName("HeaderButton")
        self._targets_button.clicked.connect(self._open_targets)
        layout.addWidget(self._targets_button)

        palette_button = QPushButton("⌘K" if sys.platform == "darwin" else "Ctrl+K")
        palette_button.setObjectName("HeaderButton")
        palette_button.setToolTip("Open command palette")
        palette_button.clicked.connect(self._open_palette)
        layout.addWidget(palette_button)
        return header

    def _open_palette(self, _checked: bool = False) -> None:
        self._palette.open()

    def _open_resolve_upns_tool(self) -> None:
        self.navigate_to("tools")
        self._tools_view.open_resolve_upns()

    def _open_resolve_devices_tool(self) -> None:
        self.navigate_to("tools")
        self._tools_view.open_resolve_devices()

    def _open_compare_entra_roles_tool(self) -> None:
        self.navigate_to("tools")
        self._tools_view.open_compare_entra_roles()

    def _open_revoke_tap_tool(self) -> None:
        self.navigate_to("tools")
        self._tools_view.open_revoke_tap()

    def _open_revoke_tap_from_dashboard(self, upn: str) -> None:
        self.navigate_to("tools")
        self._tools_view.open_revoke_tap(prefill_upn=upn.strip())

    def _open_tap_management_tool(self) -> None:
        self.navigate_to("tools")
        self._tools_view.open_tap_management()

    def _open_teams_chat_export_tool(self) -> None:
        self.navigate_to("tools")
        self._tools_view.open_teams_chat_export()
        self._apply_teams_chat_export_runtime_context()
        self._tools_view.teams_chat_export_view.refresh_readiness()

    def _apply_teams_chat_export_runtime_context(self) -> None:
        try:
            export_config = self._teams_export_store.load()
        except RuntimeError:
            from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig

            export_config = TeamsExportDeploymentConfig()
        self._tools_view.teams_chat_export_view.set_deployment_context(
            self._deployment,
            export_config,
        )

    def navigate_to(self, section: str) -> None:
        if section not in self._view_indexes:
            raise KeyError(f"Unknown section: {section}")

        previous_index = self._stack.currentIndex()
        devices_index = self._view_indexes.get("devices")
        if (
            section != "devices"
            and devices_index is not None
            and previous_index == devices_index
        ):
            self._devices_view.on_section_hidden()

        self._stack.setCurrentIndex(self._view_indexes[section])
        selected_button = None
        for key, button in self._navigation_buttons.items():
            checked = key == section
            button.setChecked(checked)
            if checked:
                selected_button = button
        if selected_button is not None:
            selected_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._title.setText(self._section_titles[section])
        self._sync_breadcrumb(section)
        if section == "identities":
            self._current_data_controller.load_users()
        elif section == "devices":
            self._current_data_controller.load_devices()
        elif section == "activity":
            try:
                self._activity_view.refresh()
            except Exception:
                logger.warning(
                    "Activity history refresh failed when opening section",
                    exc_info=True,
                )

    def _current_section(self) -> str | None:
        index = self._stack.currentIndex()
        for key, value in self._view_indexes.items():
            if value == index:
                return key
        return None

    def _sync_breadcrumb(self, section: str) -> None:
        if self._current_section() != section:
            return
        if section == "access":
            self._apply_breadcrumb("Access", self._access_view.nested_leaf())
            return
        if section == "devices":
            self._apply_breadcrumb("Devices & Assets", self._devices_view.nested_leaf())
            return
        if section == "tools":
            self._apply_breadcrumb("Tools", self._tools_view.nested_leaf())
            return
        if section == "exchange":
            self._apply_breadcrumb("Exchange", self._exchange_view.nested_leaf())
            return
        self._title.hide()
        self._header_spacer.show()

    def _apply_breadcrumb(self, parent: str, leaf: str) -> None:
        if not leaf:
            self._title.hide()
            self._header_spacer.show()
            return
        crumb = f"{parent} / {leaf}"
        self._title.setText(crumb)
        self._title.setToolTip(crumb)
        self._title.show()
        self._header_spacer.hide()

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

    def _load_deployment(self) -> DeploymentConfig | None:
        try:
            return self._deployment_store.load()
        except RuntimeError:
            return None

    def _open_deployment_setup(self, _checked: bool = False) -> None:
        connected = self._graph_controller.service.connection.session is not None
        try:
            teams_export_config = self._teams_export_store.load()
        except RuntimeError:
            teams_export_config = None
        dialog = DeploymentSetupDialog(
            self._deployment,
            self,
            teams_export_config=teams_export_config,
            graph_connected=connected,
        )
        dialog.reconnect_requested.connect(self._handle_deployment_reconnect)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        deployment = dialog.deployment
        if deployment is None:
            return
        try:
            self._deployment_store.save(deployment)
        except OSError as error:
            self._settings_view.graph_status.setText(
                f"Could not save deployment configuration: {error}"
            )
            return
        export_config = dialog.teams_export_config
        if export_config is not None:
            try:
                self._teams_export_store.save(export_config)
            except OSError as error:
                self._settings_view.graph_status.setText(
                    f"Could not save Teams export configuration: {error}"
                )
                return
        self._apply_deployment(deployment)
        self._exchange_controller.disconnect_exchange()
        self._apply_teams_chat_export_runtime_context()

    def _open_teams_integration_test(self, _checked: bool = False) -> None:
        service = self._graph_controller.service
        session = service.session
        if session is None:
            inform_action_blocked(
                self,
                "Sign in to Microsoft Graph before running the Teams integration test.",
            )
            return
        if service.auth_mode is not GraphAuthMode.DEPLOYMENT:
            inform_action_blocked(
                self,
                "Teams integration test requires deployment Graph sign-in.",
            )
            return
        dialog = TeamsIntegrationTestDialog(
            TeamsIntegrationController(service),
            session,
            parent=self,
        )
        dialog.exec()

    def _handle_deployment_reconnect(self) -> None:
        self._handle_graph_sign_out()
        self._graph_controller.connect_graph()

    def _apply_deployment(self, deployment: DeploymentConfig) -> None:
        previous_identity = deployment_identity(self._deployment)
        self._deployment = deployment
        self._settings_view.set_deployment(deployment)
        if deployment_identity(deployment) != previous_identity:
            self._action_flow.clear_ephemeral_credentials()
            self._action_flow.clear_password_reset_configuration()
            self._action_flow.clear_tap_configuration()
            self._action_flow.clear_offboarding_configuration()
            self._exchange_controller.disconnect_exchange()
            self._graph_controller.configure(graph_configuration_from(deployment))
        self._update_graph_connection(self._graph_controller.service.connection)

    def _handle_graph_sign_out(self) -> None:
        self._tap_cleanup_scheduler.stop()
        self._action_flow.clear_ephemeral_credentials()
        self._action_flow.clear_password_reset_configuration()
        self._action_flow.clear_tap_configuration()
        self._action_flow.clear_offboarding_configuration()
        self._exchange_controller.disconnect_exchange()
        self._graph_controller.sign_out()

    def _handle_graph_connection_for_exchange(self, connection: GraphConnection) -> None:
        session = connection.session
        generation = self._graph_controller.service.generation
        if session is None:
            self._exchange_controller.bind_graph_generation(generation)
            self._refresh_exchange_settings(self._exchange_service.state)
            return
        self._exchange_controller.bind_graph_generation(generation)
        self._refresh_exchange_settings(self._exchange_service.state)

    def _handle_exchange_connect(self) -> None:
        if self._exchange_controller.teardown_in_flight:
            return
        session = self._graph_controller.service.session
        if session is None or session.operator is None:
            inform_action_blocked(
                self,
                "Sign in to Microsoft Graph before connecting Exchange Online.",
            )
            return
        upn = session.operator.user_principal_name
        if not upn:
            inform_action_blocked(
                self,
                "The signed-in Graph operator UPN is unavailable.",
            )
            return
        self._exchange_controller.connect_exchange(
            user_principal_name=upn,
            graph_tenant_id=session.tenant_id,
            graph_generation=self._graph_controller.service.generation,
        )

    def _handle_exchange_operation_started(self, operation: str) -> None:
        self._settings_view.set_exchange_operation_started(operation)
        if operation == "connect":
            self._exchange_studio.set_exchange_connecting(True)
            self._dl_membership_studio.set_exchange_connecting(True)

    def _handle_exchange_operation_failed(self, _name: str, message: str) -> None:
        self._exchange_studio.set_exchange_connecting(False)
        self._dl_membership_studio.set_exchange_connecting(False)
        self._refresh_exchange_settings(self._exchange_service.state)
        self._sync_exchange_permission_binding()
        if message:
            self._settings_view.update_exchange_status(
                self._exchange_settings_lines() + (message,)
            )

    def _exchange_settings_lines(self) -> tuple[str, ...]:
        state = self._exchange_service.state
        env = state.environment
        lines: list[str] = []
        if env is not None:
            lines.append(
                "PowerShell 7: "
                + ("Available" if env.powershell_available else "Missing")
            )
            if env.module_installed:
                lines.append(
                    f"ExchangeOnlineManagement: {env.module_version or 'installed'}"
                )
            else:
                lines.append("ExchangeOnlineManagement: Missing")
        status = state.status
        if status is ExchangeSessionStatus.CONNECTED and state.connection is not None:
            lines.append(
                f"Exchange session: Connected · {state.connection.user_principal_name}"
            )
            lines.append(f"Tenant: {state.connection.tenant_id}")
        elif status is ExchangeSessionStatus.WRONG_TENANT:
            lines.append("Exchange session: Wrong tenant")
        elif status is ExchangeSessionStatus.MODULE_MISSING:
            lines.append("Exchange session: Module unavailable")
        elif status is ExchangeSessionStatus.MODULE_UNSUPPORTED:
            version = env.module_version if env else "unknown"
            lines.append(f"ExchangeOnlineManagement: {version} — unsupported")
            lines.append("Version 3.0.0 or later is required.")
        elif status is ExchangeSessionStatus.POWERSHELL_MISSING:
            lines.append("Exchange session: PowerShell 7 unavailable")
        else:
            lines.append("Exchange session: Disconnected")
        if state.last_error:
            lines.append(state.last_error)
        return tuple(lines)

    def _refresh_manage_memberships_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        connected = session is not None and (
            self._graph_controller.service.connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        users_read = False
        if session is not None:
            users_read = GraphCapability.USERS_READ in session.granted_capabilities
        policy = {
            "connected": connected,
            "users_read": users_read,
            "graph_generation": self._graph_controller.service.generation,
            "tenant_id": session.tenant_id if session else None,
        }
        self._access_view.manage_group_memberships_view.set_graph_policy(**policy)
        self._access_view.manage_access_packages_view.set_graph_policy(**policy)
        self._refresh_autopilot_assignment_policy(session)
        self._refresh_device_cleanup_policy(session)

    def _refresh_autopilot_assignment_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        connected = session is not None and (
            self._graph_controller.service.connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        autopilot_read = False
        users_read = False
        if session is not None:
            autopilot_read = (
                GraphCapability.AUTOPILOT_DEVICES_READ in session.granted_capabilities
            )
            users_read = GraphCapability.USERS_READ in session.granted_capabilities
        self._devices_view.autopilot_assignment_view.set_graph_policy(
            connected=connected,
            autopilot_read=autopilot_read,
            users_read=users_read,
            graph_generation=self._graph_controller.service.generation,
            tenant_id=session.tenant_id if session else None,
        )

    def _refresh_device_cleanup_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        connected = session is not None and (
            self._graph_controller.service.connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        autopilot_read = False
        intune_read = False
        if session is not None:
            autopilot_read = (
                GraphCapability.AUTOPILOT_DEVICES_READ in session.granted_capabilities
            )
            intune_read = (
                GraphCapability.INTUNE_MANAGED_DEVICES_READ
                in session.granted_capabilities
            )
        generation = self._graph_controller.service.generation
        tenant_id = session.tenant_id if session else None
        self._devices_view.autopilot_cleanup_view.set_graph_policy(
            connected=connected,
            autopilot_read=autopilot_read,
            intune_read=intune_read,
            graph_generation=generation,
            tenant_id=tenant_id,
        )
        self._devices_view.intune_cleanup_view.set_graph_policy(
            connected=connected,
            intune_read=intune_read,
            graph_generation=generation,
            tenant_id=tenant_id,
        )

    def _refresh_upn_resolver_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        connected = session is not None and (
            self._graph_controller.service.connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        users_read = False
        if session is not None:
            users_read = GraphCapability.USERS_READ in session.granted_capabilities
        tap_readwrite = False
        if session is not None:
            tap_readwrite = (
                GraphCapability.USER_TAP_READWRITE in session.granted_capabilities
            )
        self._tools_view.resolve_upns_view.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=self._graph_controller.service.generation,
            tenant_id=session.tenant_id if session else None,
        )
        self._tools_view.tap_revoke_view.set_graph_policy(
            connected=connected,
            tap_readwrite=tap_readwrite,
            tenant_id=session.tenant_id if session else None,
            graph_generation=self._graph_controller.service.generation,
            operator_object_id=(
                session.operator.object_id.strip()
                if session is not None and session.operator is not None
                else None
            ),
        )
        self._tools_view.tap_management_view.set_graph_policy(
            connected=connected,
            tap_readwrite=tap_readwrite,
            tenant_id=session.tenant_id if session else None,
            graph_generation=self._graph_controller.service.generation,
            operator_object_id=(
                session.operator.object_id.strip()
                if session is not None and session.operator is not None
                else None
            ),
        )
        self._tools_view.teams_chat_export_view.set_graph_policy(
            connected=connected,
            users_read=users_read,
            tenant_id=session.tenant_id if session else None,
            graph_generation=self._graph_controller.service.generation,
            operator_object_id=(
                session.operator.object_id.strip()
                if session is not None and session.operator is not None
                else None
            ),
        )
        self._apply_teams_chat_export_runtime_context()
        self._exchange_view.shared_mailbox_permissions_view.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=self._graph_controller.service.generation,
            tenant_id=session.tenant_id if session else None,
        )
        self._exchange_studio.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=self._graph_controller.service.generation,
            tenant_id=session.tenant_id if session else None,
        )
        self._dl_membership_studio.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=self._graph_controller.service.generation,
            tenant_id=session.tenant_id if session else None,
        )

    def _refresh_device_resolver_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        connected = session is not None and (
            self._graph_controller.service.connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        intune_read = False
        if session is not None:
            intune_read = (
                GraphCapability.INTUNE_MANAGED_DEVICES_READ
                in session.granted_capabilities
            )
        self._tools_view.resolve_devices_view.set_graph_policy(
            connected=connected,
            intune_read=intune_read,
            graph_generation=self._graph_controller.service.generation,
            tenant_id=session.tenant_id if session else None,
        )

    def _refresh_entra_role_compare_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        connected = session is not None and (
            self._graph_controller.service.connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        active_read = False
        eligible_read = False
        if session is not None:
            caps = session.granted_capabilities
            active_read = (
                GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ in caps
                or GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE in caps
            )
            eligible_read = (
                GraphCapability.ROLE_ELIGIBILITY_READ in caps
                or GraphCapability.ROLE_ELIGIBILITY_READWRITE in caps
            )
        self._tools_view.compare_entra_roles_view.set_graph_policy(
            connected=connected,
            active_read=active_read,
            eligible_read=eligible_read,
            graph_generation=self._graph_controller.service.generation,
        )

    def _refresh_compare_copy_policy(self, session=None) -> None:
        if session is None:
            session = self._graph_controller.service.session
        graph_copy = False
        if session is not None:
            graph_copy = (
                GraphCapability.GROUP_MEMBERS_READWRITE in session.granted_capabilities
            )
        from mono365.actions.offboarding_exchange import exchange_cleanup_available

        exchange_copy = False
        if session is not None:
            exchange_copy = exchange_cleanup_available(
                self._exchange_service,
                session.tenant_id,
            )
        self._tools_view.compare_groups_view.set_session_copy_policy(
            allows_production=session.allows_production_actions if session else False,
            graph_copy_available=graph_copy,
            exchange_copy_available=exchange_copy,
            graph_generation=self._graph_controller.service.generation,
        )

    def _refresh_exchange_settings(self, _state: object) -> None:
        self._settings_view.update_exchange_status(self._exchange_settings_lines())
        self._refresh_compare_copy_policy()
        connected = (
            self._exchange_service.state.status is ExchangeSessionStatus.CONNECTED
        )
        if self._exchange_controller.teardown_in_flight:
            self._settings_view.set_exchange_operation_started("disconnect")
        else:
            self._settings_view.reset_exchange_operation_buttons(connected=connected)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._exchange_controller.shutdown_bounded(wait_s=2.0)
        super().closeEvent(event)

    def _update_graph_connection(self, connection: GraphConnection) -> None:
        self._settings_view.update_graph_connection(connection, self._deployment)
        self._home_view.update_graph_connection(connection, self._deployment)
        session = connection.session
        powershell_test = connection.auth_mode is GraphAuthMode.POWERSHELL_TEST
        tenant_label = tenant_header_label(
            self._deployment,
            session_tenant_id=session.tenant_id if session else None,
            powershell_test=powershell_test,
        )
        self._tenant_status.setText(f"Tenant: {tenant_label}")
        if connection.state is GraphConnectionState.WRONG_TENANT:
            self._tenant_status.set_tone("bad")
        elif tenant_label in {"Not connected", "Not configured"}:
            self._tenant_status.set_tone("idle")
        else:
            self._tenant_status.set_tone("ok")
        labels = {
            GraphConnectionState.NOT_CONFIGURED: "Disconnected",
            GraphConnectionState.DISCONNECTED: "Disconnected",
            GraphConnectionState.CONNECTING: "Connecting",
            GraphConnectionState.CONNECTED: "Connected",
            GraphConnectionState.PERMISSION_LIMITED: "Permission limited",
            GraphConnectionState.WRONG_TENANT: "Wrong tenant",
            GraphConnectionState.ERROR: "Error",
        }
        graph_tones = {
            GraphConnectionState.NOT_CONFIGURED: "idle",
            GraphConnectionState.DISCONNECTED: "idle",
            GraphConnectionState.CONNECTING: "warn",
            GraphConnectionState.CONNECTED: "ok",
            GraphConnectionState.PERMISSION_LIMITED: "warn",
            GraphConnectionState.WRONG_TENANT: "bad",
            GraphConnectionState.ERROR: "bad",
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
        self._graph_status.set_tone(graph_tones[connection.state])
        connected = connection.state in {
            GraphConnectionState.CONNECTED,
            GraphConnectionState.PERMISSION_LIMITED,
        }
        self._tools_view.compare_groups_view.set_graph_connected(connected)
        self._tools_view.compare_entra_roles_view.set_graph_connected(connected)
        self._refresh_manage_memberships_policy(session)
        self._sync_manage_group_exchange_binding()
        self._sync_exchange_permission_binding()
        self._refresh_compare_copy_policy(session)
        self._refresh_upn_resolver_policy(session)
        self._refresh_device_resolver_policy(session)
        self._refresh_entra_role_compare_policy(session)
        if (
            connected
            and connection.auth_mode is GraphAuthMode.DEPLOYMENT
            and session is not None
        ):
            self._tap_cleanup_scheduler.handle_connection(connection)
            self._tap_cleanup_management.refresh_records()
        else:
            self._tap_cleanup_scheduler.stop()

    def _exchange_executable_for_graph_tenant(self) -> bool:
        from mono365.actions.offboarding_exchange import exchange_cleanup_available

        session = self._graph_controller.service.session
        if session is None:
            return False
        return exchange_cleanup_available(self._exchange_service, session.tenant_id)

    def _sync_manage_group_exchange_binding(self) -> None:
        self._access_view.manage_group_memberships_view.set_exchange_executable(
            self._exchange_executable_for_graph_tenant()
        )

    def _exchange_permission_studio_connection_status(
        self,
        *,
        graph_signed_in: bool,
        discovery_available: bool,
    ) -> str:
        if not graph_signed_in:
            return "Sign in to Microsoft Graph before connecting Exchange Online."
        if discovery_available:
            connection = self._exchange_service.state.connection
            upn = connection.user_principal_name if connection else ""
            if upn:
                return f"Exchange Online · Connected · {upn}"
            return "Exchange Online · Connected"
        if (
            self._exchange_service.state.status is ExchangeSessionStatus.WRONG_TENANT
        ):
            return (
                "Exchange Online is not available for the current Microsoft Graph tenant."
            )
        return "Exchange Online is not connected."

    def _sync_exchange_permission_binding(self, _state: object = None) -> None:
        executable = self._exchange_executable_for_graph_tenant()
        session = self._graph_controller.service.session
        graph_signed_in = session is not None and session.operator is not None
        status_line = self._exchange_permission_studio_connection_status(
            graph_signed_in=graph_signed_in,
            discovery_available=executable,
        )
        view = self._exchange_view.shared_mailbox_permissions_view
        view.set_exchange_executable(executable)
        view.set_exchange_policy(
            connected=executable,
            tenant_id=session.tenant_id if session else None,
            exchange_epoch=self._exchange_service.lifecycle_epoch,
        )
        self._exchange_studio.set_exchange_executable(executable)
        self._exchange_studio.set_exchange_policy(
            connected=executable,
            tenant_id=session.tenant_id if session else None,
            exchange_epoch=self._exchange_service.lifecycle_epoch,
        )
        self._exchange_studio.apply_exchange_connection_status(
            status_line=status_line,
            graph_signed_in=graph_signed_in,
        )
        self._dl_membership_studio.set_exchange_executable(executable)
        self._dl_membership_studio.set_exchange_policy(
            connected=executable,
            tenant_id=session.tenant_id if session else None,
            exchange_epoch=self._exchange_service.lifecycle_epoch,
        )
        self._dl_membership_studio.apply_exchange_connection_status(
            status_line=status_line,
            graph_signed_in=graph_signed_in,
        )
        if _state is not None:
            self._exchange_studio.set_exchange_connecting(False)
            self._dl_membership_studio.set_exchange_connecting(False)
        if not executable:
            view.reset_workflow()

    def _open_exchange_permission_studio(self) -> None:
        self._open_permission_studio(ExchangeDelegationResourceKind.SHARED_MAILBOX)

    def _open_distribution_list_permission_studio(self) -> None:
        self._open_distribution_list_membership_studio()

    def _open_distribution_list_membership_studio(self) -> None:
        if self._action_flow.busy:
            inform_action_blocked(
                self,
                "Another operation is currently running. "
                "Wait for it to finish before opening Distribution List Membership.",
            )
            return
        plan = self._action_flow.plan
        if plan is not None and not self._dl_membership_owns_action_flow_plan(plan):
            inform_action_blocked(
                self,
                "Another action is staged in Action Center. "
                "Finish or clear it before opening Distribution List Membership.",
            )
            return
        self.navigate_to("exchange")
        self._exchange_view._show_hub()
        if self._dl_membership_visible() and self._dl_membership_should_focus_existing():
            self._dl_membership_studio.raise_()
            self._dl_membership_studio.activateWindow()
            return
        self._sync_exchange_permission_binding()
        self._dl_membership_studio.open_clean()

    def _open_permission_studio(self, resource_kind) -> None:
        if self._action_flow.busy:
            inform_action_blocked(
                self,
                "Another operation is currently running. "
                "Wait for it to finish before opening Exchange Permission Studio.",
            )
            return
        plan = self._action_flow.plan
        if plan is not None and not self._studio_owns_action_flow_plan(plan):
            inform_action_blocked(
                self,
                "Another action is staged in Action Center. "
                "Finish or clear it before opening Exchange Permission Studio.",
            )
            return
        self.navigate_to("exchange")
        self._exchange_view._show_hub()
        if self._studio_visible() and self._exchange_studio_should_focus_existing():
            self._exchange_studio.raise_()
            self._exchange_studio.activateWindow()
            return
        self._sync_exchange_permission_binding()
        self._exchange_studio.configure(resource_kind)
        self._exchange_studio.open_clean()

    def _exchange_studio_should_focus_existing(self) -> bool:
        if self._exchange_studio.is_executing():
            return True
        plan = self._action_flow.plan
        if plan is None:
            return False
        return (
            plan.status is ActionStatus.EXECUTING
            and self._studio_owns_operation(plan.operation_id)
        )

    def _exchange_studio_prepare_pending_flag(self) -> bool:
        try:
            return bool(
                object.__getattribute__(self, "_exchange_studio_prepare_pending")
            )
        except AttributeError:
            return False

    def _exchange_studio_operation_id_value(self) -> str | None:
        try:
            return object.__getattribute__(self, "_exchange_studio_operation_id")
        except AttributeError:
            return None

    def _clear_exchange_studio_ownership(self) -> None:
        self._exchange_studio_prepare_pending = False
        self._exchange_studio_operation_id = None
        studio = getattr(self, "_exchange_studio", None)
        if studio is not None:
            studio.clear_operation_ownership()

    def _studio_owns_operation(self, operation_id: str | None) -> bool:
        owned = self._exchange_studio_operation_id_value()
        if not operation_id or not owned:
            return False
        return owned == operation_id

    def _studio_owns_action_flow_plan(self, plan) -> bool:
        if plan is None:
            return False
        if self._exchange_studio_prepare_pending_flag():
            return plan.action_id in STUDIO_EXCHANGE_ACTION_IDS
        return self._studio_owns_operation(plan.operation_id)

    def _studio_owns_plan_for_lifecycle(self, plan) -> bool:
        if plan is None:
            return False
        if self._studio_owns_operation(plan.operation_id):
            return True
        if self._exchange_studio_prepare_pending_flag():
            return plan.action_id in STUDIO_EXCHANGE_ACTION_IDS
        return False

    def _should_release_studio_owned_plan(self, plan) -> bool:
        if plan is None or self._action_flow.busy:
            return False
        if not self._studio_owns_plan_for_lifecycle(plan):
            return False
        return plan.status in _STUDIO_RELEASE_PLAN_STATUSES

    def _release_studio_owned_action_flow_plan_if_idle(self) -> None:
        plan = self._action_flow.plan
        if not self._should_release_studio_owned_plan(plan):
            return
        try:
            self._action_flow.clear_plan()
        except ValueError as error:
            logger.warning(
                "Could not release Studio-owned ActionFlow plan on close: %s",
                error,
            )
            return
        self._refresh_action_center()

    def _on_exchange_studio_workflow_closed(self) -> None:
        if self._exchange_studio.is_executing():
            return
        self._release_studio_owned_action_flow_plan_if_idle()
        self._clear_exchange_studio_ownership()

    def _dl_membership_prepare_pending_flag(self) -> bool:
        try:
            return bool(
                object.__getattribute__(self, "_dl_membership_studio_prepare_pending")
            )
        except AttributeError:
            return False

    def _dl_membership_operation_id_value(self) -> str | None:
        try:
            return object.__getattribute__(self, "_dl_membership_studio_operation_id")
        except AttributeError:
            return None

    def _clear_dl_membership_ownership(self) -> None:
        self._dl_membership_studio_prepare_pending = False
        self._dl_membership_studio_operation_id = None
        studio = getattr(self, "_dl_membership_studio", None)
        if studio is not None:
            studio.clear_operation_ownership()

    def _dl_membership_owns_operation(self, operation_id: str | None) -> bool:
        owned = self._dl_membership_operation_id_value()
        if not operation_id or not owned:
            return False
        return owned == operation_id

    def _dl_membership_owns_action_flow_plan(self, plan) -> bool:
        if plan is None:
            return False
        if self._dl_membership_prepare_pending_flag():
            return plan.action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS
        return self._dl_membership_owns_operation(plan.operation_id)

    def _dl_membership_owns_plan_for_lifecycle(self, plan) -> bool:
        if plan is None:
            return False
        if self._dl_membership_owns_operation(plan.operation_id):
            return True
        if self._dl_membership_prepare_pending_flag():
            return plan.action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS
        return False

    def _should_release_dl_membership_plan(self, plan) -> bool:
        if plan is None or self._action_flow.busy:
            return False
        if not self._dl_membership_owns_plan_for_lifecycle(plan):
            return False
        return plan.status in _STUDIO_RELEASE_PLAN_STATUSES

    def _release_dl_membership_plan_if_idle(self) -> None:
        plan = self._action_flow.plan
        if not self._should_release_dl_membership_plan(plan):
            return
        try:
            self._action_flow.clear_plan()
        except ValueError as error:
            logger.warning(
                "Could not release membership Studio-owned ActionFlow plan on close: %s",
                error,
            )
            return
        self._refresh_action_center()

    def _on_dl_membership_studio_workflow_closed(self) -> None:
        if self._dl_membership_studio.is_executing():
            return
        self._release_dl_membership_plan_if_idle()
        self._clear_dl_membership_ownership()

    def _dl_membership_visible(self) -> bool:
        try:
            studio = object.__getattribute__(self, "_dl_membership_studio")
        except Exception:
            return False
        try:
            return studio is not None and studio.isVisible()
        except Exception:
            return False

    def _dl_membership_should_focus_existing(self) -> bool:
        if self._dl_membership_studio.is_executing():
            return True
        plan = self._action_flow.plan
        if plan is None:
            return False
        return (
            plan.status is ActionStatus.EXECUTING
            and self._dl_membership_owns_operation(plan.operation_id)
        )

    def _studio_visible(self) -> bool:
        try:
            studio = object.__getattribute__(self, "_exchange_studio")
        except Exception:
            return False
        try:
            return studio is not None and studio.isVisible()
        except Exception:
            return False

    def _on_access_workflow_open(self, workflow: str) -> None:
        if workflow == "manage_group_memberships":
            self._open_manage_group_memberships()
        elif workflow == "manage_access_packages":
            self._open_manage_access_packages()

    def _on_devices_workflow_open(self, workflow: str) -> None:
        if workflow == "autopilot_assignment":
            self._open_autopilot_assignment()
        elif workflow == "autopilot_cleanup":
            self._open_autopilot_cleanup()
        elif workflow == "intune_cleanup":
            self._open_intune_cleanup()

    def _open_manage_group_memberships(self) -> None:
        view = self._access_view.manage_group_memberships_view
        if not self._begin_fresh_workflow_entry(
            view,
            staged_action_id=ACTION_MANAGE_GROUP_MEMBERSHIPS,
        ):
            return
        self.navigate_to("access")
        self._access_view.open_manage_group_memberships()
        view.focus_users_input()

    def _open_manage_access_packages(self) -> None:
        view = self._access_view.manage_access_packages_view
        if not self._begin_fresh_workflow_entry(
            view,
            staged_action_id=ACTION_MANAGE_ACCESS_PACKAGES,
        ):
            return
        self.navigate_to("access")
        self._access_view.open_manage_access_packages()
        view.focus_users_input()

    def _open_autopilot_assignment(self) -> None:
        view = self._devices_view.autopilot_assignment_view
        if not self._begin_fresh_workflow_entry(view, staged_action_id=""):
            return
        self.navigate_to("devices")
        self._devices_view.open_autopilot_assignment()
        view.focus_device_search()

    def _open_autopilot_cleanup(self) -> None:
        view = self._devices_view.autopilot_cleanup_view
        if not self._begin_fresh_workflow_entry(
            view,
            staged_action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        ):
            return
        self.navigate_to("devices")
        self._devices_view.open_autopilot_cleanup()

    def _review_autopilot_deregistration(self, selected: object) -> None:
        candidates = selected if isinstance(selected, tuple) else ()
        try:
            self._action_flow.prepare_deregister_autopilot_devices(candidates)
        except ValueError as error:
            inform_action_blocked(self, str(error))

    def _review_intune_device_delete(self, selected: object) -> None:
        candidates = selected if isinstance(selected, tuple) else ()
        try:
            self._action_flow.prepare_delete_intune_devices(candidates)
        except ValueError as error:
            inform_action_blocked(self, str(error))

    def _execute_exchange_studio(self) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id not in STUDIO_EXCHANGE_ACTION_IDS:
            return
        if not self._studio_owns_operation(plan.operation_id):
            return
        if not self._exchange_studio.confirmation_token_matches():
            return
        try:
            self._action_flow.confirm_plan()
            self._action_flow.execute()
        except ValueError as error:
            self._exchange_studio.show_prepare_error(str(error))

    def _execute_dl_membership_studio(self) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id not in STUDIO_DL_MEMBERSHIP_ACTION_IDS:
            return
        if not self._dl_membership_owns_operation(plan.operation_id):
            return
        if not self._dl_membership_studio.confirmation_token_matches():
            return
        try:
            self._action_flow.confirm_plan()
            self._action_flow.execute()
        except ValueError as error:
            self._dl_membership_studio.show_prepare_error(str(error))

    def _studio_review_exchange_permissions(self, request: object) -> None:
        self._exchange_studio_prepare_pending = True
        try:
            self._action_flow.prepare_shared_mailbox_permissions(request)
        except ValueError as error:
            self._exchange_studio_prepare_pending = False
            inform_action_blocked(self, str(error))

    def _studio_review_distribution_list_members(self, request: object) -> None:
        self._dl_membership_studio_prepare_pending = True
        try:
            if not isinstance(request, DistributionListMembershipReviewRequest):
                raise ValueError("Distribution list membership review is invalid.")
            self._action_flow.prepare_distribution_list_members(request)
        except Exception as error:
            self._dl_membership_studio_prepare_pending = False
            self._dl_membership_studio.finish_preparing()
            self._dl_membership_studio.show_prepare_error(str(error))
            if not self._dl_membership_studio.isVisible():
                inform_action_blocked(self, str(error))

    def _studio_review_shared_mailbox_permissions(self, request: object) -> None:
        self._studio_review_exchange_permissions(request)

    def _review_shared_mailbox_permissions(self, request: object) -> None:
        try:
            self._action_flow.prepare_shared_mailbox_permissions(request)
        except ValueError as error:
            inform_action_blocked(self, str(error))

    def _open_intune_cleanup(self) -> None:
        view = self._devices_view.intune_cleanup_view
        if not self._begin_fresh_workflow_entry(
            view,
            staged_action_id=ACTION_DELETE_INTUNE_DEVICES,
        ):
            return
        self.navigate_to("devices")
        self._devices_view.open_intune_cleanup()

    def _open_asset_handover(self) -> None:
        self.navigate_to("devices")
        store = AssetHandoverStore(self._paths.asset_handover_database)
        service = AssetHandoverService(
            store,
            self._paths.asset_handover_dir / "pdfs",
            activity_log=self._paths.activity_audit_file,
        )
        graph_service = self._graph_controller.service
        session = graph_service.session
        operator = session.operator if session is not None else None
        studio = AssetHandoverStudio(
            service,
            graph=graph_service if session is not None else None,
            handover_dir=self._paths.asset_handover_dir,
            tenant_id=session.tenant_id if session is not None else None,
            operator_object_id=operator.object_id if operator is not None else None,
            operator_upn=operator.user_principal_name if operator is not None else None,
            operator_display_name=operator.display_name if operator is not None else None,
            parent=self,
        )
        studio.exec()

    def _on_manage_membership_users_changed(self) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id != ACTION_MANAGE_GROUP_MEMBERSHIPS:
            return
        self._action_flow.clear_plan()
        self._action_center_view.show_plan(None, None)

    def _on_manage_access_packages_users_changed(self) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id != ACTION_MANAGE_ACCESS_PACKAGES:
            return
        self._action_flow.clear_plan()
        self._action_center_view.show_plan(None, None)

    def _on_manage_access_packages_selection_changed(self) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id != ACTION_MANAGE_ACCESS_PACKAGES:
            return
        self._action_flow.clear_plan()
        self._action_center_view.show_plan(None, None)

    _DEPLOYMENT_AUTH_REQUIRED_MESSAGE = (
        "Deployment authentication is required for production actions."
    )

    def _finish_pending_access_review_prepare(
        self,
        action_id: str,
        error: str | None = None,
    ) -> None:
        if self.__dict__.get("_pending_review_action_id") == action_id:
            if "_pending_review_action_id" in self.__dict__:
                self.__dict__["_pending_review_action_id"] = None
        if action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            self._access_view.manage_group_memberships_view.finish_review_prepare(
                error
            )
        elif action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            self._access_view.manage_access_packages_view.finish_review_prepare(
                error
            )

    def _handle_manage_access_packages_prepare(
        self,
        targets,
        assign_keys: tuple[tuple[str, str], ...],
        remove_package_ids: tuple[str, ...],
    ) -> None:
        session = self._graph_controller.service.session
        if session is None or not session.allows_production_actions:
            self._finish_pending_access_review_prepare(
                ACTION_MANAGE_ACCESS_PACKAGES,
                self._DEPLOYMENT_AUTH_REQUIRED_MESSAGE,
            )
            inform_action_blocked(self, self._DEPLOYMENT_AUTH_REQUIRED_MESSAGE)
            return
        try:
            self._pending_review_action_id = ACTION_MANAGE_ACCESS_PACKAGES
            self._action_flow.prepare_manage_access_packages(
                targets,
                assign_keys,
                remove_package_ids,
            )
        except ValueError as error:
            self._finish_pending_access_review_prepare(
                ACTION_MANAGE_ACCESS_PACKAGES,
                str(error),
            )
            inform_action_blocked(self, str(error))
            return

    def _handle_manage_group_memberships_prepare(
        self,
        targets: tuple[TargetIdentity, ...],
        add_group_ids: tuple[str, ...],
        remove_group_ids: tuple[str, ...],
    ) -> None:
        session = self._graph_controller.service.session
        if session is None or not session.allows_production_actions:
            self._finish_pending_access_review_prepare(
                ACTION_MANAGE_GROUP_MEMBERSHIPS,
                self._DEPLOYMENT_AUTH_REQUIRED_MESSAGE,
            )
            inform_action_blocked(self, self._DEPLOYMENT_AUTH_REQUIRED_MESSAGE)
            return
        try:
            self._pending_review_action_id = ACTION_MANAGE_GROUP_MEMBERSHIPS
            self._action_flow.prepare_manage_group_memberships(
                targets,
                add_group_ids,
                remove_group_ids,
            )
        except ValueError as error:
            self._finish_pending_access_review_prepare(
                ACTION_MANAGE_GROUP_MEMBERSHIPS,
                str(error),
            )
            inform_action_blocked(self, str(error))
            return

    def _handle_compare_copy_prepare(self, direction, selected_group_ids) -> None:
        result = self._tools_view.compare_groups_view.comparison_result()
        if result is None:
            inform_action_blocked(self, "Run a complete comparison before copying.")
            return
        try:
            self._action_flow.prepare_group_membership_copy(
                result,
                direction,
                selected_group_ids,
            )
        except ValueError as error:
            inform_action_blocked(self, str(error))

    def _graph_operation_started(self, operation: str) -> None:
        if operation == "connect":
            self._settings_view.set_graph_connecting(True)
            self._graph_status.setText("Graph: Connecting")
            self._graph_status.set_tone("warn")

    def _graph_operation_failed(self, operation: str, message: str) -> None:
        if operation == "connect":
            self._settings_view.set_graph_connecting(False)
            self._settings_view.graph_status.setText(message)
            self._graph_status.setText("Graph: Error")
            self._graph_status.set_tone("bad")

    def _update_report_catalog(self, catalog: CurrentSnapshotCatalog) -> None:
        self._home_view.update_catalog(catalog)
        changed_families = self._current_data_controller.update_catalog(catalog)
        if catalog.source_state is ReportSourceState.NOT_CONFIGURED:
            summary = "Reports: Not configured"
            report_tone = "idle"
        elif catalog.source_state is ReportSourceState.UNAVAILABLE:
            summary = "Reports: Source unavailable"
            report_tone = "bad"
        elif catalog.family_count == 0:
            summary = "Reports: No data"
            report_tone = "warn"
        else:
            freshness = catalog.freshness(now=catalog.scanned_at)
            freshness_label = {
                FreshnessState.NO_DATA: "No data",
                FreshnessState.FRESH: "Fresh",
                FreshnessState.AGING: "Aging",
                FreshnessState.STALE: "Stale",
            }[freshness]
            summary = f"Reports: {catalog.family_count} families · {freshness_label}"
            report_tone = {
                FreshnessState.NO_DATA: "warn",
                FreshnessState.FRESH: "ok",
                FreshnessState.AGING: "warn",
                FreshnessState.STALE: "bad",
            }[freshness]
        self._report_status.setText(summary)
        self._report_status.set_tone(report_tone)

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
        self._report_status.set_tone("bad")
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

    def _on_identity_action(self, action_id: str) -> None:
        if action_id == "tools.revoke_tap":
            self._open_revoke_tap_tool()
            return
        self._start_action(action_id)

    def _start_action(self, action_id: str) -> None:
        session = self._graph_controller.service.session
        if session is None or not session.allows_production_actions:
            inform_action_blocked(
                self,
                "Deployment authentication is required for production actions.",
            )
            return
        if not self._prepare_palette_action_start(action_id):
            return
        try:
            self._action_flow.start_action(action_id)
        except ValueError as error:
            inform_action_blocked(self, str(error))
            return
        self.navigate_to("action_center")
        dialog = ActionTargetChooserDialog(
            self._action_flow.plan.action_label if self._action_flow.plan else action_id,
            self._targets,
            self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            self._action_flow.clear_plan()
            self._action_center_view.show_plan(None, None)
            return
        try:
            if dialog.use_basket:
                self._action_flow.prepare_basket_targets(self._targets.snapshot())
            else:
                self._action_flow.prepare_manual_input(dialog.pasted_text)
        except ValueError as error:
            inform_action_blocked(self, str(error))
            self._action_flow.clear_plan()
            return

    def _assisted_resolution_available(self) -> bool:
        return bool(self._action_flow.manual_unresolved_targets())

    def _leave_resolve_upns_tool(self) -> None:
        self._upn_resolver.invalidate_pending()
        self._tools_view.resolve_upns_view.invalidate_bulk_state()

    def _leave_resolve_devices_tool(self) -> None:
        self._device_resolver.invalidate_pending()
        self._tools_view.resolve_devices_view.invalidate_state()

    def _open_compare_assisted(self, slot: int, token: str, controller) -> None:
        self._compare_assisted_fetch_controller = controller
        self._compare_assisted_user(slot, token)

    def _compare_assisted_user(self, slot: int, token: str) -> None:
        from mono365.ui.assisted_user_resolution import AssistedUserResolutionDialog

        dialog = AssistedUserResolutionDialog((token,), parent=self)
        self._assisted_dialog = dialog
        self._compare_assisted_slot = slot
        self._pending_assisted_token = None
        self._assisted_apply_pending = False
        dialog.search_requested.connect(self._assisted_search_requested)
        dialog.apply_requested.connect(self._compare_assisted_apply_requested)
        dialog.exec()
        self._assisted_dialog = None

    def _compare_assisted_apply_requested(self, input_token: str, object_id: str) -> None:
        session = self._graph_controller.service.session
        if session is None:
            inform_action_blocked(self, "Connect to Microsoft Graph before continuing.")
            return
        controller = getattr(
            self,
            "_compare_assisted_fetch_controller",
            self._group_compare,
        )
        try:
            controller.fetch_user_by_id(
                self._compare_assisted_slot,
                object_id,
                input_token=input_token,
                search_generation=self._assisted_search_generation,
                search_tenant_id=self._assisted_search_tenant_id,
            )
        except ValueError as error:
            inform_action_blocked(self, str(error))

    def _open_assisted_resolution(self) -> None:
        tokens = tuple(
            target.input_token
            for target in self._action_flow.manual_unresolved_targets()
            if target.input_token
        )
        if not tokens:
            return
        from mono365.ui.assisted_user_resolution import AssistedUserResolutionDialog

        dialog = AssistedUserResolutionDialog(tokens, parent=self)
        self._assisted_dialog = dialog
        self._pending_assisted_token = None
        self._assisted_apply_pending = False
        dialog.search_requested.connect(self._assisted_search_requested)
        dialog.apply_requested.connect(self._assisted_apply_requested)
        dialog.exec()
        self._assisted_dialog = None
        self._refresh_action_center()

    def _assisted_search_requested(self, input_token: str, search_text: str) -> None:
        if self._assisted_dialog is not None:
            self._assisted_dialog.set_search_busy(True)
            self._assisted_dialog.set_status("Searching live users…")
        self._action_flow.start_assisted_search(input_token, search_text)

    def _assisted_search_completed(self, payload) -> None:
        self._assisted_search_generation = payload.graph_generation
        self._assisted_search_tenant_id = payload.tenant_id
        if self._assisted_dialog is None:
            return
        self._assisted_dialog.set_search_busy(False)
        self._assisted_dialog.set_candidates(
            payload.input_token,
            payload.result.candidates,
            search_text=payload.search_text,
        )
        if payload.result.candidates:
            self._assisted_dialog.set_status(
                "Select a user and click Use selected user."
            )
        else:
            self._assisted_dialog.set_status(
                "No likely matches. Try a different search."
            )

    def _assisted_search_failed(self, message: str) -> None:
        if self._assisted_dialog is not None:
            self._assisted_dialog.set_search_busy(False)
            self._assisted_dialog.set_status(message)

    def _assisted_apply_requested(self, input_token: str, object_id: str) -> None:
        self._pending_assisted_token = input_token
        self._assisted_apply_pending = True
        try:
            self._action_flow.apply_assisted_selection(
                input_token,
                object_id,
                search_generation=self._assisted_search_generation,
                search_tenant_id=self._assisted_search_tenant_id,
            )
        except ValueError as error:
            self._clear_pending_assisted_apply()
            inform_action_blocked(self, str(error))

    def _clear_pending_assisted_apply(self) -> None:
        self._pending_assisted_token = None
        self._assisted_apply_pending = False

    def _action_plan_changed(self, plan) -> None:
        if (
            self._assisted_dialog is not None
            and self._assisted_apply_pending
            and self._pending_assisted_token
            and plan is not None
        ):
            self._assisted_dialog.mark_token_resolved(self._pending_assisted_token)
            self._clear_pending_assisted_apply()
        self._sync_workflow_views_for_plan(plan)
        self._refresh_action_center()

    def _begin_fresh_workflow_entry(self, view, *, staged_action_id: str) -> bool:
        plan = self._action_flow.plan
        plan_status = plan.status if plan is not None else None
        if not fresh_entry_allowed(
            action_busy=self._action_flow.busy,
            plan_status=plan_status,
        ):
            inform_action_blocked(
                self,
                "Finish the current operation before starting a new one.",
            )
            return False
        if getattr(view, "workflow_blocks_fresh_entry", lambda: False)():
            inform_action_blocked(
                self,
                "This workflow is still executing. Wait for it to finish.",
            )
            return False
        if plan is not None and plan.status is ActionStatus.PREVIEW_READY:
            if staged_action_id and plan.action_id == staged_action_id:
                if hasattr(view, "begin_new_operation"):
                    view.begin_new_operation()
                if not self._clear_action_plan_if_allowed():
                    inform_action_blocked(
                        self,
                        "The staged preview could not be cleared.",
                    )
                    return False
                return True
            inform_action_blocked(
                self,
                "Another action is staged in Action Center. "
                "Finish it, use New action, or return to that workflow before "
                "opening a different one.",
            )
            return False
        if hasattr(view, "begin_new_operation"):
            view.begin_new_operation()
        return True

    def _clear_action_plan_if_allowed(self) -> bool:
        plan = self._action_flow.plan
        if not can_release_action_plan(
            action_busy=self._action_flow.busy,
            plan_status=plan.status if plan else None,
        ):
            return False
        try:
            self._action_flow.clear_plan()
        except ValueError:
            return False
        self._refresh_action_center()
        return True

    def _prepare_palette_action_start(self, action_id: str) -> bool:
        plan = self._action_flow.plan
        if not can_release_action_plan(
            action_busy=self._action_flow.busy,
            plan_status=plan.status if plan else None,
        ):
            inform_action_blocked(
                self,
                "Finish the current operation before starting a new one.",
            )
            return False
        if plan is None:
            return True
        if plan.action_id == action_id:
            if plan.status is ActionStatus.PREVIEW_READY:
                self._reset_workflow_surface_for_action(action_id)
                return self._clear_action_plan_if_allowed()
            if plan_is_terminal(plan.status):
                self._reset_workflow_surface_for_action(action_id)
                return self._clear_action_plan_if_allowed()
            return True
        if plan.status is ActionStatus.PREVIEW_READY:
            inform_action_blocked(
                self,
                "Another action is staged in Action Center. "
                "Finish it or use New action before starting a different operation.",
            )
            return False
        if plan_is_terminal(plan.status):
            self._reset_workflow_surface_for_action(plan.action_id)
            return self._clear_action_plan_if_allowed()
        inform_action_blocked(
            self,
            "Another operation is in progress. Finish it before starting a new one.",
        )
        return False

    def _sync_workflow_views_for_plan(self, plan) -> None:
        if plan is None:
            return
        if plan.status is ActionStatus.EXECUTING:
            self._mark_workflow_executing(plan.action_id)
        elif plan_is_terminal(plan.status):
            self._mark_workflow_completed(plan.action_id)

    def _mark_workflow_executing(self, action_id: str) -> None:
        if action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            self._access_view.manage_group_memberships_view.mark_workflow_executing()
        elif action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            self._access_view.manage_access_packages_view.mark_workflow_executing()

    def _mark_workflow_completed(self, action_id: str) -> None:
        if action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            self._access_view.manage_group_memberships_view.mark_workflow_completed()
        elif action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            self._access_view.manage_access_packages_view.mark_workflow_completed()
        elif action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            pass
        elif action_id == ACTION_DELETE_INTUNE_DEVICES:
            pass

    def _reset_workflow_surface_for_action(self, action_id: str) -> None:
        if action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            self._access_view.manage_group_memberships_view.begin_new_operation()
        elif action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            self._access_view.manage_access_packages_view.begin_new_operation()
        elif action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            self._tools_view.compare_groups_view.begin_new_operation()
        elif action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            self._devices_view.autopilot_cleanup_view.begin_new_operation()
        elif action_id == ACTION_DELETE_INTUNE_DEVICES:
            self._devices_view.intune_cleanup_view.begin_new_operation()
        elif action_id in STUDIO_EXCHANGE_ACTION_IDS:
            if not self._exchange_studio.is_executing():
                self._exchange_studio.reset_workflow()
            self._clear_exchange_studio_ownership()
        elif action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS:
            if not self._dl_membership_studio.is_executing():
                self._dl_membership_studio.reset_workflow()
            self._clear_dl_membership_ownership()
        elif action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            self._exchange_view.shared_mailbox_permissions_view.begin_new_operation()

    def _navigate_to_workflow_origin(self, action_id: str) -> None:
        section = workflow_origin_section(action_id)
        if section:
            self.navigate_to(section)
        if action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            self._access_view.open_manage_group_memberships()
            self._access_view.manage_group_memberships_view.focus_users_input()
        elif action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            self._access_view.open_manage_access_packages()
            self._access_view.manage_access_packages_view.focus_users_input()
        elif action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            self._tools_view.open_compare_groups()
        elif action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            self._devices_view.open_autopilot_cleanup()
        elif action_id == ACTION_DELETE_INTUNE_DEVICES:
            self._devices_view.open_intune_cleanup()
        elif action_id in STUDIO_EXCHANGE_ACTION_IDS:
            self._open_exchange_permission_studio()
        elif action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS:
            self._open_distribution_list_membership_studio()
        elif action_id in IDENTITY_PRODUCTION_ACTION_IDS:
            pass

    def _on_action_center_new_action(self) -> None:
        plan = self._action_flow.plan
        if plan is None:
            return
        if not can_release_action_plan(
            action_busy=self._action_flow.busy,
            plan_status=plan.status,
        ):
            inform_action_blocked(
                self,
                "Finish the current operation before starting a new one.",
            )
            return
        action_id = plan.action_id
        self._reset_workflow_surface_for_action(action_id)
        if not self._clear_action_plan_if_allowed():
            inform_action_blocked(
                self,
                "The current operation could not be cleared.",
            )
            return
        self._navigate_to_workflow_origin(action_id)

    def _action_preflight_changed(self, preflight) -> None:
        self._refresh_action_center()
        plan = self._action_flow.plan
        if (
            plan is not None
            and plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS
            and preflight is not None
            and preflight.ready_for_preview
        ):
            self.navigate_to("action_center")
        if (
            plan is not None
            and preflight is not None
            and plan.action_id
            in {
                ACTION_MANAGE_GROUP_MEMBERSHIPS,
                ACTION_MANAGE_ACCESS_PACKAGES,
            }
            and self.__dict__.get("_pending_review_action_id") == plan.action_id
        ):
            if preflight.ready_for_preview:
                self._finish_pending_access_review_prepare(plan.action_id)
                self.navigate_to("action_center")
            else:
                blocked_message = (
                    preflight.blocked_reason
                    or "The preview could not be prepared for the current selection."
                )
                self._finish_pending_access_review_prepare(
                    plan.action_id,
                    blocked_message,
                )
        if (
            plan is not None
            and plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES
            and preflight is not None
            and preflight.ready_for_preview
        ):
            self.navigate_to("action_center")
        if (
            plan is not None
            and plan.action_id == ACTION_DELETE_INTUNE_DEVICES
            and preflight is not None
            and preflight.ready_for_preview
        ):
            self.navigate_to("action_center")
        self._maybe_prompt_password_reset_options(preflight)
        self._maybe_prompt_tap_options(preflight)
        self._maybe_prompt_offboarding_options(preflight)
        if (
            plan is not None
            and plan.action_id in STUDIO_EXCHANGE_ACTION_IDS
            and self._exchange_studio_prepare_pending_flag()
            and preflight is not None
            and preflight.ready_for_preview
        ):
            self._exchange_studio_prepare_pending = False
            self._exchange_studio_operation_id = plan.operation_id
            self._exchange_studio.set_operation_id(plan.operation_id)
            self._exchange_studio.set_preparing(False)
            scope = (
                self._action_flow.distribution_group_delegation_scope
                if plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS
                else self._action_flow.shared_mailbox_delegation_scope
            )
            self._exchange_studio.present_review(
                plan,
                preflight,
                scope,
            )
        if (
            plan is not None
            and plan.action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS
            and self._dl_membership_prepare_pending_flag()
            and preflight is not None
        ):
            self._dl_membership_studio_prepare_pending = False
            self._dl_membership_studio_operation_id = plan.operation_id
            self._dl_membership_studio.set_operation_id(plan.operation_id)
            self._dl_membership_studio.present_review(
                plan,
                preflight,
                self._action_flow.distribution_list_membership_scope,
            )

    def _action_preparation_started(self) -> None:
        self._action_center_view.set_busy(
            True,
            message="Preparing preview… resolving live targets.",
        )
        if self._exchange_studio_prepare_pending_flag():
            self._exchange_studio.set_preparing(True)
            self._exchange_studio.show_review_page()
        if self._dl_membership_prepare_pending_flag():
            self._dl_membership_studio.set_preparing(True)
            self._dl_membership_studio.show_review_page()

    def _action_preparation_failed(self, message: str) -> None:
        pending = self.__dict__.get("_pending_review_action_id")
        if pending in {
            ACTION_MANAGE_GROUP_MEMBERSHIPS,
            ACTION_MANAGE_ACCESS_PACKAGES,
        }:
            self._finish_pending_access_review_prepare(pending, message)
        elif "_pending_review_action_id" in self.__dict__:
            self.__dict__["_pending_review_action_id"] = None
        if self._assisted_apply_pending and self._assisted_dialog is not None:
            self._clear_pending_assisted_apply()
            self._assisted_dialog.set_status(message)
        self._action_center_view.set_busy(False)
        self._refresh_action_center()
        if self._exchange_studio_prepare_pending_flag():
            self._exchange_studio_prepare_pending = False
            self._exchange_studio.set_preparing(False)
            self._exchange_studio.show_prepare_error(message)
            return
        if self._dl_membership_prepare_pending_flag():
            self._dl_membership_studio_prepare_pending = False
            self._dl_membership_studio.finish_preparing()
            self._dl_membership_studio.show_prepare_error(message)
            return
        if pending in {
            ACTION_MANAGE_GROUP_MEMBERSHIPS,
            ACTION_MANAGE_ACCESS_PACKAGES,
        }:
            return
        inform_action_blocked(self, message)

    def _action_busy_changed(self, busy: bool) -> None:
        plan = self._action_flow.plan
        if busy and plan and plan.status is ActionStatus.EXECUTING:
            self._action_center_view.set_busy(True, message="Executing action…")
            if (
                plan.action_id in STUDIO_EXCHANGE_ACTION_IDS
                and self._studio_owns_operation(plan.operation_id)
            ):
                self._exchange_studio.set_executing(True)
            if (
                plan.action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS
                and self._dl_membership_owns_operation(plan.operation_id)
            ):
                self._dl_membership_studio.set_executing(True)
        elif not busy:
            self._refresh_action_center()
            if (
                plan is not None
                and plan.action_id in STUDIO_EXCHANGE_ACTION_IDS
                and self._studio_owns_operation(plan.operation_id)
                and plan.status is not ActionStatus.EXECUTING
            ):
                self._exchange_studio.set_executing(False)
            if (
                plan is not None
                and plan.action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS
                and self._dl_membership_owns_operation(plan.operation_id)
                and plan.status is not ActionStatus.EXECUTING
            ):
                self._dl_membership_studio.set_executing(False)
            if (
                self._dl_membership_prepare_pending_flag()
                and self._dl_membership_studio.is_preparing()
                and (
                    plan is None
                    or plan.action_id not in STUDIO_DL_MEMBERSHIP_ACTION_IDS
                )
            ):
                self._dl_membership_studio_prepare_pending = False
                self._dl_membership_studio.finish_preparing()
                self._dl_membership_studio.show_prepare_error(
                    "Preview could not be prepared. Refresh and try again."
                )

    def _refresh_action_center(self) -> None:
        plan = self._action_flow.plan
        password_ready = True
        password_summary = None
        tap_ready = True
        tap_summary = None
        offboarding_ready = True
        offboarding_summary = None
        if plan is not None and plan.action_id == ACTION_RESET_PASSWORD:
            password_ready = self._action_flow.password_reset_configured
            password_summary = self._action_flow.password_reset_preview_summary
        if plan is not None and plan.action_id == ACTION_CREATE_TAP:
            tap_ready = self._action_flow.tap_configured
            tap_summary = self._action_flow.tap_preview_summary
        if plan is not None and plan.action_id == ACTION_OFFBOARD_USERS:
            offboarding_ready = self._action_flow.offboarding_configured
            offboarding_summary = self._action_flow.offboarding_preview_summary
        group_copy_summary = None
        group_copy_ready = True
        if plan is not None and plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            group_copy_summary = self._action_flow.group_copy_preview_summary
            group_copy_ready = self._action_flow.group_copy_ready
        group_management_summary = None
        group_management_ready = True
        if plan is not None and plan.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            group_management_summary = self._action_flow.group_management_preview_summary
            group_management_ready = self._action_flow.group_management_ready
        access_package_management_summary = None
        access_package_management_ready = True
        if plan is not None and plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            access_package_management_summary = (
                self._action_flow.access_package_management_preview_summary
            )
            access_package_management_ready = (
                self._action_flow.access_package_management_ready
            )
        autopilot_deregistration_summary = None
        autopilot_deregistration_ready = True
        if plan is not None and plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            autopilot_deregistration_summary = (
                self._action_flow.autopilot_deregistration_preview_summary
            )
            autopilot_deregistration_ready = (
                self._action_flow.autopilot_deregistration_ready
            )
        intune_device_delete_summary = None
        intune_device_delete_ready = True
        intune_device_delete_wipe = False
        if plan is not None and plan.action_id == ACTION_DELETE_INTUNE_DEVICES:
            intune_device_delete_summary = (
                self._action_flow.intune_device_delete_preview_summary
            )
            intune_device_delete_ready = self._action_flow.intune_device_delete_ready
            scope = self._action_flow.intune_device_delete_scope
            if scope is not None:
                from mono365.actions.intune_cleanup import IntuneDeleteEffect

                intune_device_delete_wipe = scope.effect is IntuneDeleteEffect.WIPE
        shared_mailbox_delegation_summary = None
        shared_mailbox_delegation_ready = True
        if plan is not None and plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            shared_mailbox_delegation_summary = (
                self._action_flow.shared_mailbox_delegation_preview_summary
            )
            shared_mailbox_delegation_ready = (
                self._action_flow.shared_mailbox_delegation_ready
            )
        if plan is not None and plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS:
            shared_mailbox_delegation_summary = (
                self._action_flow.distribution_list_delegation_preview_summary
            )
            shared_mailbox_delegation_ready = (
                self._action_flow.distribution_group_delegation_ready
            )
        if plan is not None and plan.action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
            shared_mailbox_delegation_summary = (
                self._action_flow.distribution_list_membership_preview_summary
            )
            shared_mailbox_delegation_ready = (
                self._action_flow.distribution_list_membership_ready
            )
        self._action_center_view.show_plan(
            self._action_flow.plan,
            self._action_flow.preflight,
            execution=self._action_flow.last_execution,
            busy=self._action_flow.busy,
            password_reset_summary=password_summary,
            password_reset_ready=password_ready,
            tap_summary=tap_summary,
            tap_ready=tap_ready,
            offboarding_summary=offboarding_summary,
            offboarding_ready=offboarding_ready,
            group_copy_summary=group_copy_summary,
            group_copy_ready=group_copy_ready,
            group_management_summary=group_management_summary,
            group_management_ready=group_management_ready,
            access_package_management_summary=access_package_management_summary,
            access_package_management_ready=access_package_management_ready,
            autopilot_deregistration_summary=autopilot_deregistration_summary,
            autopilot_deregistration_ready=autopilot_deregistration_ready,
            intune_device_delete_summary=intune_device_delete_summary,
            intune_device_delete_ready=intune_device_delete_ready,
            intune_device_delete_wipe=intune_device_delete_wipe,
            shared_mailbox_delegation_summary=shared_mailbox_delegation_summary,
            shared_mailbox_delegation_ready=shared_mailbox_delegation_ready,
            assisted_resolution_available=self._assisted_resolution_available(),
        )

    def _maybe_prompt_password_reset_options(self, preflight) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id != ACTION_RESET_PASSWORD:
            return
        if preflight is None or not preflight.ready_for_preview:
            return
        if self._action_flow.password_reset_configured:
            return
        from mono365.ui.password_reset_dialog import PasswordResetOptionsDialog

        dialog = PasswordResetOptionsDialog(plan.targets, self)
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.options is None:
            self._action_flow.clear_plan()
            self._action_center_view.show_plan(None, None)
            return
        self._action_flow.configure_password_reset(
            dialog.options,
            manual_password=dialog.take_manual_password(),
        )
        dialog.deleteLater()
        self._refresh_action_center()

    def _offboarding_discovery_ready(self, _inventory) -> None:
        self._maybe_prompt_offboarding_options(self._action_flow.preflight)

    def _maybe_prompt_offboarding_options(self, preflight) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id != ACTION_OFFBOARD_USERS:
            return
        if preflight is None or not preflight.ready_for_preview:
            return
        if self._action_flow.offboarding_configured:
            return
        session = self._graph_controller.service.session
        if session is None:
            return
        inventory = self._action_flow.offboarding_inventory
        if inventory is None:
            self._action_flow.start_offboarding_discovery()
            return
        from mono365.ui.offboarding_options_dialog import OffboardingOptionsDialog

        from mono365.actions.offboarding_exchange import exchange_cleanup_available

        exchange_connected = exchange_cleanup_available(
            self._exchange_service, session.tenant_id
        )
        dialog = OffboardingOptionsDialog(
            plan.targets,
            inventory,
            session,
            exchange_connected=exchange_connected,
            parent=self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.options is None:
            self._action_flow.clear_plan()
            self._action_center_view.show_plan(None, None)
            return
        self._action_flow.configure_offboarding(
            dialog.options,
            inventory,
            session.granted_capabilities,
        )
        dialog.deleteLater()
        self._refresh_action_center()

    def _maybe_prompt_tap_options(self, preflight) -> None:
        plan = self._action_flow.plan
        if plan is None or plan.action_id != ACTION_CREATE_TAP:
            return
        if preflight is None or not preflight.ready_for_preview:
            return
        if self._action_flow.tap_configured:
            return
        from mono365.ui.tap_options_dialog import TapOptionsDialog

        dialog = TapOptionsDialog(plan.targets, self)
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.options is None:
            self._action_flow.clear_plan()
            self._action_center_view.show_plan(None, None)
            return
        self._action_flow.configure_tap(dialog.options)
        dialog.deleteLater()
        self._refresh_action_center()

    def _confirm_and_execute(self) -> None:
        plan = self._action_flow.plan
        if plan is None or not plan.ready_to_confirm:
            return
        if (
            plan.action_id == ACTION_RESET_PASSWORD
            and not self._action_flow.password_reset_configured
        ):
            inform_action_blocked(self, "Configure password reset options before executing.")
            return
        if plan.action_id == ACTION_CREATE_TAP and not self._action_flow.tap_configured:
            inform_action_blocked(
                self,
                "Configure Temporary Access Pass options before executing.",
            )
            return
        if (
            plan.action_id == ACTION_OFFBOARD_USERS
            and not self._action_flow.offboarding_configured
        ):
            inform_action_blocked(self, "Configure offboarding options before executing.")
            return
        if plan.status is not ActionStatus.PREVIEW_READY:
            self._action_flow.refresh_preflight()
            plan = self._action_flow.plan
        if plan is None or plan.status is not ActionStatus.PREVIEW_READY:
            inform_action_blocked(self, "Resolve blocked targets before executing.")
            return
        offboarding_confirmation = None
        group_copy_confirmation = None
        group_management_confirmation = None
        if plan.action_id == ACTION_OFFBOARD_USERS:
            from mono365.actions.offboarding_preview import (
                format_offboarding_confirmation_summary,
            )

            options = self._action_flow.offboarding_options
            inventory = self._action_flow.offboarding_inventory
            if options is not None and inventory is not None:
                session = self._graph_controller.service.session
                granted = (
                    session.granted_capabilities
                    if session is not None
                    else frozenset()
                )
                offboarding_confirmation = format_offboarding_confirmation_summary(
                    options,
                    inventory,
                    granted=granted,
                )
        if plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            from mono365.actions.group_membership_copy import scope_requires_exchange

            group_copy_confirmation = self._action_flow.group_copy_preview_summary
            scope = self._action_flow.group_copy_scope
            if scope is not None and scope_requires_exchange(scope):
                group_copy_confirmation = (
                    (group_copy_confirmation or "")
                    + "\n\nExchange Online membership changes are included."
                )
        if plan.action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
            from mono365.actions.group_membership_management_prepare import (
                scope_requires_exchange as management_scope_requires_exchange,
            )

            group_management_confirmation = (
                self._action_flow.group_management_preview_summary
            )
            scope = self._action_flow.group_management_scope
            if scope is not None and management_scope_requires_exchange(scope):
                group_management_confirmation = (
                    (group_management_confirmation or "")
                    + "\n\nExchange Online membership changes are included."
                )
        access_package_management_confirmation = None
        if plan.action_id == ACTION_MANAGE_ACCESS_PACKAGES:
            access_package_management_confirmation = (
                self._action_flow.access_package_management_preview_summary
            )
        autopilot_deregistration_confirmation = None
        if plan.action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
            autopilot_deregistration_confirmation = (
                self._action_flow.autopilot_deregistration_preview_summary
            )
        intune_device_delete_confirmation = None
        intune_device_delete_wipe = False
        intune_device_delete_lines: tuple[str, ...] = ()
        if plan.action_id == ACTION_DELETE_INTUNE_DEVICES:
            from mono365.actions.intune_cleanup import IntuneDeleteEffect
            from mono365.actions.intune_device_delete_preview import (
                format_intune_device_delete_confirmation_lines,
            )

            intune_device_delete_confirmation = (
                self._action_flow.intune_device_delete_preview_summary
            )
            scope = self._action_flow.intune_device_delete_scope
            if scope is not None:
                intune_device_delete_wipe = scope.effect is IntuneDeleteEffect.WIPE
                intune_device_delete_lines = (
                    format_intune_device_delete_confirmation_lines(scope)
                )
        shared_mailbox_delegation_confirmation = None
        if plan.action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
            from mono365.actions.shared_mailbox_delegation_preview import (
                shared_mailbox_confirmation_summary,
            )

            scope = self._action_flow.shared_mailbox_delegation_scope
            if scope is not None:
                shared_mailbox_delegation_confirmation = (
                    shared_mailbox_confirmation_summary(scope)
                )
        delete_users_confirmation_lines: tuple[str, ...] = ()
        if plan.action_id == ACTION_DELETE_USERS:
            from mono365.actions.user_delete_preview import (
                format_delete_users_confirmation_lines,
            )

            delete_users_confirmation_lines = format_delete_users_confirmation_lines(
                plan
            )
        dialog = ActionConfirmDialog(
            plan,
            self,
            offboarding_confirmation=offboarding_confirmation,
            group_copy_confirmation=group_copy_confirmation,
            group_management_confirmation=group_management_confirmation,
            access_package_management_confirmation=access_package_management_confirmation,
            autopilot_deregistration_confirmation=autopilot_deregistration_confirmation,
            intune_device_delete_confirmation=intune_device_delete_confirmation,
            intune_device_delete_wipe=intune_device_delete_wipe,
            intune_device_delete_lines=intune_device_delete_lines,
            delete_users_confirmation_lines=delete_users_confirmation_lines,
            shared_mailbox_delegation_confirmation=shared_mailbox_delegation_confirmation,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._action_flow.confirm_plan()
        try:
            self._action_flow.execute()
        except ValueError as error:
            inform_action_blocked(self, str(error))
            self._refresh_action_center()

    def _action_execution_done(self, outcome) -> None:
        if outcome.plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
            self._tools_view.compare_groups_view.invalidate_after_copy_execution()
        if outcome.plan.action_id == ACTION_DELETE_USERS:
            self._current_data_controller.load_users()
        self._mark_workflow_completed(outcome.plan.action_id)
        self._refresh_action_center()
        try:
            self._activity_view.refresh()
        except Exception:
            logger.warning(
                "Activity history refresh failed after action execution",
                exc_info=True,
            )
        if (
            outcome.plan.action_id in STUDIO_EXCHANGE_ACTION_IDS
            and self._studio_owns_operation(outcome.plan.operation_id)
        ):
            self._exchange_studio.present_results(self._action_flow.last_execution)
        if (
            outcome.plan.action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS
            and self._dl_membership_owns_operation(outcome.plan.operation_id)
        ):
            self._dl_membership_studio.present_results(self._action_flow.last_execution)
        if outcome.ephemeral_credentials:
            from mono365.ui.credential_result import (
                CredentialCreatedDialog,
                copy_bulk_to_clipboard,
                copy_secret_to_clipboard,
                format_credentials_for_clipboard,
            )

            credentials = outcome.ephemeral_credentials
            if outcome.tap_copy_to_clipboard:
                if len(credentials) == 1:
                    copy_secret_to_clipboard(credentials[0].secret_value)
                else:
                    rows = [
                        (
                            item.target_display_name or "—",
                            item.target_upn or "—",
                            item.secret_value,
                        )
                        for item in credentials
                    ]
                    copy_bulk_to_clipboard(format_credentials_for_clipboard(rows))
            dialog = CredentialCreatedDialog(
                credentials,
                self,
                graph_session_service=(
                    self._graph_controller.service
                    if self._graph_controller.service.auth_mode is GraphAuthMode.DEPLOYMENT
                    and self._graph_controller.service.session is not None
                    else None
                ),
                cleanup_store=self._tap_cleanup_store,
                cleanup_notifier=self._tap_cleanup_registration,
            )
            dialog.exec()
            dialog.deleteLater()
            self._action_flow.clear_ephemeral_credentials()

    def _action_execution_failed(self, message: str) -> None:
        self._refresh_action_center()
        plan = self._action_flow.plan
        if plan is not None and self._studio_owns_operation(plan.operation_id):
            self._exchange_studio.set_executing(False)
            self._exchange_studio.show_prepare_error(message)
            return
        if plan is not None and self._dl_membership_owns_operation(plan.operation_id):
            self._dl_membership_studio.set_executing(False)
            self._dl_membership_studio.show_prepare_error(message)
            return
        inform_action_blocked(self, message)

    def _action_audit_warning(self, message: str) -> None:
        inform_action_blocked(self, message)
