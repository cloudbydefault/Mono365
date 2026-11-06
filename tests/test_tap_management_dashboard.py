"""TAP Management dashboard helpers and UI wiring."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mono365.actions.tap_management_dashboard import (
    TapDashboardTapState,
    cleanup_records_for_dashboard,
    evaluate_tap_dashboard_status,
    filter_operator_cleanup_records,
    partition_cleanup_for_user,
    tap_dashboard_state_label,
)
from mono365.graph.errors import GraphNetworkError, GraphPermissionError
from mono365.graph.models import LiveUser
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
METHOD = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)


def _session(*, caps: frozenset | None = None):
    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.capabilities import GraphCapability
    from mono365.graph.models import GraphSession, OperatorIdentity

    granted = frozenset({GraphCapability.USER_TAP_READWRITE}) if caps is None else caps
    return GraphSession(
        tenant_id=TENANT,
        account_name="operator@contoso.com",
        username="operator@contoso.com",
        home_account_id="home",
        granted_capabilities=granted,
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _user() -> LiveUser:
    return LiveUser(
        id=USER,
        display_name="Adele Vance",
        user_principal_name="adele@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=None,
        department=None,
        company_name=None,
        job_title=None,
    )


def _method() -> TapAuthenticationMethod:
    return TapAuthenticationMethod(
        method_id=METHOD,
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )


def _record(*, slots: tuple[TapCleanupTapSlot, ...] = (), sender: str = OPERATOR, record_id: str | None = None):
    return TapMessageCleanupRecord(
        record_id=record_id or "33333333-3333-4333-8333-333333333333",
        tenant_id=TENANT,
        sender_object_id=sender,
        chat_id="19:peer@thread.v2",
        message_id="1700000000000",
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.SCHEDULED,
        tap_slots=slots,
    )


def test_evaluate_tap_dashboard_status_loaded(monkeypatch) -> None:
    client = MagicMock()
    monkeypatch.setattr(
        "mono365.actions.tap_management_dashboard.list_user_tap_methods",
        lambda _client, _user_id: (_method(),),
    )
    snapshot = evaluate_tap_dashboard_status(client, _user(), session=_session(), now=NOW)
    assert snapshot.state is TapDashboardTapState.LOADED
    assert snapshot.method is not None


def test_evaluate_tap_dashboard_status_no_tap(monkeypatch) -> None:
    client = MagicMock()
    monkeypatch.setattr(
        "mono365.actions.tap_management_dashboard.list_user_tap_methods",
        lambda _client, _user_id: (),
    )
    snapshot = evaluate_tap_dashboard_status(client, _user(), session=_session(), now=NOW)
    assert snapshot.state is TapDashboardTapState.NO_TAP


def test_evaluate_tap_dashboard_status_unknown_multiple(monkeypatch) -> None:
    client = MagicMock()
    monkeypatch.setattr(
        "mono365.actions.tap_management_dashboard.list_user_tap_methods",
        lambda _client, _user_id: (_method(), _method()),
    )
    snapshot = evaluate_tap_dashboard_status(client, _user(), session=_session(), now=NOW)
    assert snapshot.state is TapDashboardTapState.UNKNOWN


def test_evaluate_tap_dashboard_status_permission_denied(monkeypatch) -> None:
    client = MagicMock()

    def _raise(*_args, **_kwargs):
        raise GraphPermissionError(details=MagicMock(message="denied", request_id=None, status=403))

    monkeypatch.setattr(
        "mono365.actions.tap_management_dashboard.list_user_tap_methods",
        _raise,
    )
    snapshot = evaluate_tap_dashboard_status(client, _user(), session=_session(), now=NOW)
    assert snapshot.state is TapDashboardTapState.PERMISSION_DENIED


def test_evaluate_tap_dashboard_status_network_error(monkeypatch) -> None:
    client = MagicMock()

    def _raise(*_args, **_kwargs):
        raise GraphNetworkError(details=MagicMock(message="offline", request_id=None, status=0))

    monkeypatch.setattr(
        "mono365.actions.tap_management_dashboard.list_user_tap_methods",
        _raise,
    )
    snapshot = evaluate_tap_dashboard_status(client, _user(), session=_session(), now=NOW)
    assert snapshot.state is TapDashboardTapState.NETWORK_ERROR


def test_evaluate_tap_dashboard_status_missing_capability() -> None:
    client = MagicMock()
    snapshot = evaluate_tap_dashboard_status(
        client,
        _user(),
        session=_session(caps=frozenset()),
        now=NOW,
    )
    assert snapshot.state is TapDashboardTapState.PERMISSION_DENIED


def test_filter_operator_cleanup_records() -> None:
    slotted = _record(
        slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
    )
    legacy = _record(record_id="44444444-4444-4444-8444-444444444444")
    foreign = _record(sender=OTHER, record_id="55555555-5555-4555-8555-555555555555")
    other_tenant = TapMessageCleanupRecord(
        record_id="66666666-6666-4666-8666-666666666666",
        tenant_id=OTHER,
        sender_object_id=OPERATOR,
        chat_id="19:peer@thread.v2",
        message_id="1700000000001",
        cleanup_due_at=NOW + timedelta(hours=2),
        status=TapCleanupStatus.SCHEDULED,
    )
    filtered = filter_operator_cleanup_records(
        (slotted, legacy, foreign, other_tenant),
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
    )
    assert filtered == (slotted, legacy)


def test_partition_cleanup_for_user() -> None:
    slotted = _record(
        slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
    )
    other_slot = _record(
        record_id="77777777-7777-4777-8777-777777777777",
        slots=(TapCleanupTapSlot(user_object_id=OTHER, authentication_method_id=METHOD),),
    )
    legacy = _record(record_id="88888888-8888-4888-8888-888888888888")
    associated, legacy_rows = partition_cleanup_for_user(
        (slotted, other_slot, legacy),
        user_object_id=USER,
    )
    assert associated == (slotted,)
    assert legacy_rows == (legacy,)


def test_cleanup_records_for_dashboard_scopes_user() -> None:
    slotted = _record(
        slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
    )
    legacy = _record(record_id="99999999-9999-4999-8999-999999999999")
    associated, legacy_rows = cleanup_records_for_dashboard(
        (slotted, legacy),
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        selected_user_object_id=USER,
    )
    assert associated == (slotted,)
    assert legacy_rows == (legacy,)


def test_tap_dashboard_state_labels_cover_distinct_states() -> None:
    assert tap_dashboard_state_label(TapDashboardTapState.NO_TAP) == "No TAP"
    assert tap_dashboard_state_label(TapDashboardTapState.NETWORK_ERROR) == "Network error"


@pytest.fixture
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_tap_management_view_clears_on_session_change(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    view._apply_resolved_user(_user(), input_token="adele@contoso.com")
    assert view._user_picker.input_text() == "adele@contoso.com"
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=2,
        operator_object_id=OPERATOR,
    )
    assert view._resolved_user is None
    assert view._user_picker.input_text() == ""
    view.close()


def test_editing_user_preserves_search_input(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    view._apply_resolved_user(_user(), input_token="adele@contoso.com")
    view._identity_name.setText("Adele Vance")
    view._user_picker.selection_changed.connect(view._on_picker_selection_changed)
    picker_input = view._user_picker._input
    picker_input.setText("bob@contoso.com")
    view._user_picker._on_text_edited("bob@contoso.com")
    qapp.processEvents()
    assert view._resolved_user is None
    assert picker_input.text() == "bob@contoso.com"
    assert view._identity_name.text() == "—"
    assert view._summary_scope.text() == "Scope: single user"
    view.close()


def _sample_cleanup_records():
    associated = _record(
        record_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
    )
    legacy = _record(record_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    return associated, legacy


def test_cleanup_table_selection_is_exclusive(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    associated, legacy = _sample_cleanup_records()
    view._associated_records = (associated,)
    view._legacy_records = (legacy,)
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))

    view._associated_table.selectRow(0)
    qapp.processEvents()
    assert view._active_cleanup_table is view._associated_table
    assert view._selected_cleanup_record() is associated

    view._legacy_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._legacy_table)
    qapp.processEvents()
    assert view._active_cleanup_table is view._legacy_table
    assert view._selected_cleanup_record() is legacy
    assert view._associated_table.currentRow() < 0

    view._legacy_table.clearSelection()
    view._legacy_table.setCurrentCell(-1, -1)
    view._on_cleanup_table_selection_changed(view._legacy_table)
    assert view._selected_cleanup_record() is None
    view.close()


def test_cleanup_selection_restored_after_refresh(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView
    from mono365.ui.tap_management_state import TapManagementCleanupPayload

    view = TapManagementView()
    view._graph_generation = 1
    associated, legacy = _sample_cleanup_records()
    view._associated_records = (associated,)
    view._legacy_records = (legacy,)
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))
    view._associated_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._associated_table)
    payload = TapManagementCleanupPayload(
        associated=(associated,),
        legacy=(legacy,),
        cleanup_token=1,
        session_generation=1,
    )
    view._on_cleanup_loaded(payload)
    assert view._selected_cleanup_record() is associated
    view.close()


def test_cleanup_selection_restored_when_rows_reordered(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView
    from mono365.ui.tap_management_state import TapManagementCleanupPayload

    first = _record(
        record_id="11111111-1111-4111-8111-111111111111",
        slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
    )
    second = _record(
        record_id="22222222-2222-4222-8222-222222222222",
        slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
    )
    view = TapManagementView()
    view._graph_generation = 1
    view._associated_records = (first, second)
    view._populate_table(view._associated_table, (first, second))
    view._associated_table.selectRow(1)
    view._on_cleanup_table_selection_changed(view._associated_table)
    assert view._selected_cleanup_record() is second

    payload = TapManagementCleanupPayload(
        associated=(second, first),
        legacy=(),
        cleanup_token=2,
        session_generation=1,
    )
    view._on_cleanup_loaded(payload)
    selected = view._selected_cleanup_record()
    assert selected is not None
    assert selected.record_id == second.record_id
    assert view._associated_table.currentRow() == 0
    view.close()


def test_cleanup_selection_cleared_when_record_removed(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView
    from mono365.ui.tap_management_state import TapManagementCleanupPayload

    associated, legacy = _sample_cleanup_records()
    view = TapManagementView()
    view._graph_generation = 1
    view._associated_records = (associated,)
    view._legacy_records = (legacy,)
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))
    view._associated_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._associated_table)
    view._sync_buttons()
    assert view._inspect_cleanup.isEnabled()

    payload = TapManagementCleanupPayload(
        associated=(),
        legacy=(legacy,),
        cleanup_token=3,
        session_generation=1,
    )
    view._on_cleanup_loaded(payload)
    assert view._selected_cleanup_record() is None
    assert not view._inspect_cleanup.isEnabled()
    view.close()


def test_inspect_disabled_when_current_row_not_selected(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    associated, legacy = _sample_cleanup_records()
    view._associated_records = (associated,)
    view._populate_table(view._associated_table, (associated,))
    view._associated_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._associated_table)
    view._sync_buttons()
    assert view._inspect_cleanup.isEnabled()

    view._associated_table.clearSelection()
    view._sync_buttons()
    assert view._associated_table.currentRow() == 0
    assert view._selected_cleanup_record() is None
    assert not view._inspect_cleanup.isEnabled()
    view.close()


def test_switching_cleanup_tables_updates_inspect_target(qapp) -> None:
    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    associated, legacy = _sample_cleanup_records()
    view._associated_records = (associated,)
    view._legacy_records = (legacy,)
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))

    view._associated_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._associated_table)
    assert view._selected_cleanup_record() is associated

    view._legacy_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._legacy_table)
    assert view._selected_cleanup_record() is legacy

    view._associated_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._associated_table)
    assert view._selected_cleanup_record() is associated
    view.close()


def test_stale_tap_status_does_not_apply_after_user_change(qapp) -> None:
    from mono365.actions.tap_management_dashboard import TapDashboardTapSnapshot, TapDashboardTapState
    from mono365.ui.tap_management_state import TapManagementStatusPayload
    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    view._graph_generation = 1
    view._apply_resolved_user(_user(), input_token="adele@contoso.com")
    view._tap_status_user_id = USER
    other = LiveUser(
        id=OTHER,
        display_name="Bob",
        user_principal_name="bob@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
        external_user_state=None,
        on_premises_sync_enabled=None,
        department=None,
        company_name=None,
        job_title=None,
    )
    view._apply_resolved_user(other, input_token="bob@contoso.com")
    stale = TapManagementStatusPayload(
        user=_user(),
        snapshot=TapDashboardTapSnapshot(
            TapDashboardTapState.LOADED,
            None,
            _method(),
            NOW,
        ),
        status_token=1,
        session_generation=1,
    )
    view._on_tap_status(stale)
    assert view._tap_state.text() == "—"
    view.close()


def test_controller_releases_workers_after_resolve(qapp, qtbot) -> None:
    from unittest.mock import MagicMock, patch

    from mono365.ui.tap_management_state import TapManagementController

    service = MagicMock()
    service.session = _session()
    service.generation = 1
    users_api = MagicMock()
    service.graph_client.return_value = MagicMock()
    live = _user()
    target = MagicMock()
    target.is_resolved = True
    target.live_user = live
    target.resolution_error = None
    users_api.get.return_value = live

    controller = TapManagementController(service)
    with patch(
        "mono365.ui.tap_management_state.resolve_manual_users",
        return_value=(target,),
    ):
        with patch("mono365.ui.tap_management_state.GraphUsers", return_value=users_api):
            controller.resolve_user("adele@contoso.com")
            qtbot.waitUntil(lambda: not controller.busy, timeout=5000)

    assert controller.worker_count == 0


def test_controller_releases_workers_after_failure(qapp, qtbot) -> None:
    from unittest.mock import MagicMock

    from mono365.ui.tap_management_state import TapManagementController

    service = MagicMock()
    service.session = _session()
    service.generation = 1

    def _boom() -> None:
        raise RuntimeError("network down")

    controller = TapManagementController(service)
    controller._busy = True
    controller._start_worker(_boom, 1, controller._search_done)
    qtbot.waitUntil(lambda: not controller.busy, timeout=5000)
    assert controller.worker_count == 0


def test_tools_view_open_revoke_prefills_upn(qapp) -> None:
    from mono365.ui.views.tools import ToolsView

    tools = ToolsView()
    tools.open_revoke_tap(prefill_upn="adele@contoso.com")
    assert tools.tap_revoke_view._search.text() == "adele@contoso.com"
    tools.close()


def test_tools_hub_exposes_tap_management_card(qapp) -> None:
    from mono365.ui.views.tools import ToolsHubPage

    hub = ToolsHubPage()
    assert hub.tap_management_card.title() == "TAP Management"
    hub.close()


def test_tap_management_screenshot_920x720(qapp) -> None:
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QPixmap

    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    view._apply_resolved_user(_user(), input_token="adele@contoso.com")
    associated, legacy = _sample_cleanup_records()
    view._associated_records = (associated,)
    view._legacy_records = (legacy,)
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))
    view._tap_state.setText("TAP present")
    view._summary_tap.setText("TAP: TAP present")
    view._summary_cleanup.setText("Cleanup: 2 record(s)")
    view.resize(920, 720)
    view.show()
    qapp.processEvents()
    pixmap = QPixmap(QSize(920, 720))
    view.render(pixmap)
    target = (
        Path(__file__).resolve().parents[1]
        / "docs/feature/tap-management-dashboard/screenshot-920x720.png"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    assert pixmap.save(str(target), "PNG")
    assert view._scroll.verticalScrollBar().maximum() > 0
    view.close()


def test_tap_management_cleanup_tables_independent_column_widths(
    qapp, tmp_path, monkeypatch
) -> None:
    from PyQt6.QtCore import QSettings

    from mono365.ui.table_column_layout import (
        _active_layout_controller,
        reset_table_layout_settings_cache,
    )
    from mono365.ui.views.tap_management import TapManagementView

    reset_table_layout_settings_cache()
    ini_path = tmp_path / "table_columns.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    monkeypatch.setattr(
        "mono365.ui.table_column_layout.get_table_layout_settings",
        lambda: settings,
    )
    view = TapManagementView()
    associated, legacy = _sample_cleanup_records()
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))
    view._associated_table.horizontalHeader().resizeSection(2, 260)
    view._associated_table.horizontalHeader().resizeSection(3, 300)
    view._legacy_table.horizontalHeader().resizeSection(2, 180)
    for table in (view._associated_table, view._legacy_table):
        controller = _active_layout_controller(table.horizontalHeader())
        assert controller is not None, "expected column layout controller on cleanup table"
        controller.flush_now()
    view.close()

    reloaded = TapManagementView()
    reloaded._populate_table(reloaded._associated_table, (associated,))
    reloaded._populate_table(reloaded._legacy_table, (legacy,))
    assert reloaded._associated_table.horizontalHeader().sectionSize(2) == 260
    assert reloaded._associated_table.horizontalHeader().sectionSize(3) == 300
    assert reloaded._legacy_table.horizontalHeader().sectionSize(2) == 180
    reloaded.close()


def test_tap_management_cleanup_context_menu_reset_independent_tables(
    qapp, tmp_path, monkeypatch, qtbot
) -> None:
    """Right-click reset on Associated must not alter Legacy persisted widths."""
    from PyQt6.QtCore import QPoint, QSettings
    from PyQt6.QtGui import QContextMenuEvent
    from PyQt6.QtWidgets import QApplication, QMenu

    from mono365.ui.table_column_layout import reset_table_layout_settings_cache
    from mono365.ui.views.tap_management import TapManagementView

    def _open_reset(header, *, column_index: int | None = None):
        vp = header.viewport()
        table_inner = header.parentWidget()
        assert table_inner is not None
        table_inner.show()
        qtbot.addWidget(table_inner)
        if column_index is not None:
            x = header.sectionPosition(column_index) + max(3, header.sectionSize(column_index) // 2)
            x = min(x, max(1, vp.width() - 2))
            local = QPoint(x, max(2, vp.height() // 2))
        else:
            local = QPoint(10, max(2, vp.height() // 2))
        global_pos = vp.mapToGlobal(local)
        QApplication.sendEvent(
            vp,
            QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse,
                local,
                global_pos,
            ),
        )
        qapp.processEvents()
        menu = qapp.activePopupWidget()
        assert isinstance(menu, QMenu)
        reset_act = next(
            (a for a in menu.actions() if a.text() == "Reset column widths"), None
        )
        assert reset_act is not None
        return reset_act

    reset_table_layout_settings_cache()
    ini_path = tmp_path / "tap_table_columns.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    monkeypatch.setattr(
        "mono365.ui.table_column_layout.get_table_layout_settings",
        lambda: settings,
    )
    associated, legacy = _sample_cleanup_records()
    view = TapManagementView()
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))
    assoc_h = view._associated_table.horizontalHeader()
    legacy_h = view._legacy_table.horizontalHeader()
    assoc_h.resizeSection(2, 280)
    legacy_h.resizeSection(2, 195)

    reset_act = _open_reset(assoc_h, column_index=2)
    reset_act.trigger()
    qapp.processEvents()
    default_assoc_col2 = 160
    assert assoc_h.sectionSize(2) == default_assoc_col2
    assert legacy_h.sectionSize(2) == 195

    reset_act2 = _open_reset(legacy_h, column_index=2)
    reset_act2.trigger()
    qapp.processEvents()
    default_legacy_col2 = 160
    assert legacy_h.sectionSize(2) == default_legacy_col2
    view.close()

    view2 = TapManagementView()
    view2._populate_table(view2._associated_table, (associated,))
    view2._populate_table(view2._legacy_table, (legacy,))
    assert view2._associated_table.horizontalHeader().sectionSize(2) == default_assoc_col2
    assert view2._legacy_table.horizontalHeader().sectionSize(2) == default_legacy_col2
    view2.close()


def test_tap_management_cleanup_selection_after_refresh_with_resized_columns(
    qapp, tmp_path, monkeypatch
) -> None:
    from PyQt6.QtCore import QSettings

    from mono365.ui.table_column_layout import reset_table_layout_settings_cache
    from mono365.ui.views.tap_management import TapManagementView
    from mono365.ui.tap_management_state import TapManagementCleanupPayload

    reset_table_layout_settings_cache()
    ini_path = tmp_path / "table_columns.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    monkeypatch.setattr(
        "mono365.ui.table_column_layout.get_table_layout_settings",
        lambda: settings,
    )
    view = TapManagementView()
    view._graph_generation = 1
    associated, legacy = _sample_cleanup_records()
    view._associated_records = (associated,)
    view._legacy_records = (legacy,)
    view._populate_table(view._associated_table, (associated,))
    view._populate_table(view._legacy_table, (legacy,))
    view._associated_table.horizontalHeader().resizeSection(1, 220)
    view._legacy_table.selectRow(0)
    view._on_cleanup_table_selection_changed(view._legacy_table)
    payload = TapManagementCleanupPayload(
        associated=(associated,),
        legacy=(legacy,),
        cleanup_token=1,
        session_generation=1,
    )
    view._on_cleanup_loaded(payload)
    selected = view._selected_cleanup_record()
    assert selected is not None
    assert selected.record_id == legacy.record_id
    view.close()


def test_tap_management_resized_cleanup_columns_screenshot(qapp) -> None:
    from PyQt6.QtCore import QPoint, QSize
    from PyQt6.QtGui import QPixmap

    from mono365.ui.views.tap_management import TapManagementView

    view = TapManagementView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    view._apply_resolved_user(_user(), input_token="adele@contoso.com")
    associated_rows = tuple(
        _record(
            record_id=f"{index:08d}-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            slots=(TapCleanupTapSlot(user_object_id=USER, authentication_method_id=METHOD),),
        )
        for index in range(6)
    )
    legacy_rows = tuple(
        _record(record_id=f"{index:08d}-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        for index in range(5)
    )
    view._populate_table(view._associated_table, associated_rows)
    view._populate_table(view._legacy_table, legacy_rows)
    view._summary_cleanup.setText("Cleanup: 11 record(s)")
    default_dir = (
        Path(__file__).resolve().parents[1]
        / "docs/feature/resizable-table-columns"
    )
    default_dir.mkdir(parents=True, exist_ok=True)
    view.resize(920, 720)
    view.show()
    qapp.processEvents()
    content = view._scroll.widget()
    assert content is not None
    table_top = view._associated_table.mapTo(content, QPoint(0, 0)).y()
    scroll = view._scroll.verticalScrollBar()
    scroll.setValue(max(0, table_top - 24))
    qapp.processEvents()
    before = QPixmap(QSize(920, 720))
    view.render(before)
    assert before.save(str(default_dir / "screenshot-tap-management-before.png"), "PNG")
    header = view._associated_table.horizontalHeader()
    header.resizeSection(0, 120)
    header.resizeSection(2, 280)
    header.resizeSection(4, 240)
    legacy_header = view._legacy_table.horizontalHeader()
    legacy_header.resizeSection(1, 200)
    legacy_header.resizeSection(3, 260)
    qapp.processEvents()
    after = QPixmap(QSize(920, 720))
    view.render(after)
    assert after.save(
        str(default_dir / "screenshot-tap-management-after-resized.png"),
        "PNG",
    )
    view.close()
