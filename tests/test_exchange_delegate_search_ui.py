"""Exchange shared mailbox delegate live search."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import (
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    build_default_registry,
)
from mono365.actions.engine import ActionEngine
from mono365.exchange.errors import ExchangeError
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.exchange.models import ExchangeDelegateSearchResult, ExchangeSessionStatus
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnection, GraphConnectionState, GraphSession, LiveUser, OperatorIdentity
from mono365.tools.upn_resolver import UpnResolutionRow, UpnResolutionStatus
from mono365.ui.exchange_delegate_search_state import (
    LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS,
    LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS,
    ExchangeDelegateSearchController,
    ExchangeDelegateSearchPayload,
)
from mono365.ui.exchange_delegate_selector import (
    DELEGATE_MODE_PASTE,
    DELEGATE_MODE_SEARCH,
    ExchangeDelegateSelectorWidget,
    delegate_result_selectable,
    target_identity_from_delegate,
)
from mono365.ui.main_window import MainWindow
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload, UpnResolutionBatch
from mono365.ui.views.shared_mailbox_permissions import (
    WORKFLOW_PAGE_DELEGATES,
    SharedMailboxPermissionsView,
)

TENANT = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"
ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ALEX_UPN = "alex.wilber@contoso.com"
NOW = datetime(2026, 10, 1, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _alex(**kwargs) -> ExchangeDelegateSearchResult:
    defaults = {
        "exchange_identity": "Alex Wilber",
        "display_name": "Alex Wilber",
        "primary_smtp_address": "AlexW@contoso.com",
        "user_principal_name": "AlexW@contoso.com",
        "external_directory_object_id": ALEX_ID,
        "recipient_type_details": "UserMailbox",
        "account_enabled": None,
        "user_type": None,
    }
    defaults.update(kwargs)
    return ExchangeDelegateSearchResult(**defaults)


def _exchange_policy(
    widget: ExchangeDelegateSelectorWidget,
    *,
    connected: bool = True,
    tenant_id: str | None = TENANT,
    exchange_epoch: int = 1,
) -> None:
    widget.set_exchange_policy(
        connected=connected,
        tenant_id=tenant_id,
        exchange_epoch=exchange_epoch,
    )


def _graph_policy(
    widget: ExchangeDelegateSelectorWidget,
    *,
    connected: bool = True,
    users_read: bool = False,
    graph_generation: int = 1,
    tenant_id: str | None = TENANT,
) -> None:
    widget.set_graph_policy(
        connected=connected,
        users_read=users_read,
        graph_generation=graph_generation,
        tenant_id=tenant_id,
    )


@pytest.fixture
def selector(qapp) -> ExchangeDelegateSelectorWidget:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _exchange_policy(widget)
    _graph_policy(widget, users_read=False)
    return widget


def test_powershell_test_style_enables_exchange_search(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _graph_policy(widget, users_read=False)
    _exchange_policy(widget, connected=True)
    assert widget._search.isEnabled()
    assert widget._paste_toggle.isHidden()
    assert "User.Read.All" in widget._bulk_unavailable.text()


def test_exchange_disconnected_disables_search_and_clears(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _exchange_policy(widget, connected=True)
    widget._selected_order = [ALEX_ID]
    widget._selected_users[ALEX_ID] = _alex()
    _exchange_policy(widget, connected=False)
    assert not widget._search.isEnabled()
    assert widget._selected_order == []


def test_users_read_all_absent_keeps_search_enabled(selector) -> None:
    assert selector._search.isEnabled()
    assert selector._paste_toggle.isHidden()
    assert selector.delegate_mode == DELEGATE_MODE_SEARCH


def test_paste_mode_hidden_by_default(selector) -> None:
    assert selector.delegate_mode == DELEGATE_MODE_SEARCH
    assert selector._mode_stack.currentIndex() == DELEGATE_MODE_SEARCH
    selector.show_paste_mode()
    assert selector.delegate_mode == DELEGATE_MODE_SEARCH


def test_paste_mode_opens_on_demand(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _exchange_policy(widget)
    _graph_policy(widget, users_read=True)
    assert widget.delegate_mode == DELEGATE_MODE_SEARCH
    assert not widget._paste_toggle.isHidden()
    dialog = widget.create_paste_dialog()
    assert dialog is not None
    assert dialog.windowTitle() == "Paste multiple users"
    assert "Apply selected delegates" in dialog._apply.text()
    dialog.close()
    assert widget.delegate_mode == DELEGATE_MODE_SEARCH


def test_losing_users_read_hides_paste(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _exchange_policy(widget)
    _graph_policy(widget, users_read=True)
    assert widget.create_paste_dialog() is not None
    _graph_policy(widget, users_read=False)
    assert widget.delegate_mode == DELEGATE_MODE_SEARCH
    assert widget._paste_toggle.isHidden()
    assert widget.create_paste_dialog() is None


def test_exchange_epoch_change_clears_selection(selector) -> None:
    selector._selected_order = [ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    _exchange_policy(selector, exchange_epoch=2)
    assert selector._selected_order == []


def test_tenant_change_clears_selection(selector) -> None:
    selector._selected_order = [ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    _exchange_policy(selector, tenant_id=TENANT_B)
    assert selector._selected_order == []


def test_alex_w_starts_debounced_search(selector) -> None:
    selector._search.setText("alex w")
    selector._on_query_edited("alex w")
    assert selector._search_debounce.isActive()


def test_debounce_interval() -> None:
    assert LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS == 300


def test_flush_search_calls_controller(selector) -> None:
    controller = selector._search_controller
    selector._search.setText("alex w")
    selector._flush_search()
    controller.search_users.assert_called_once_with("alex w")


def test_one_character_does_not_query(selector) -> None:
    controller = selector._search_controller
    selector._search.setText("a")
    selector._on_query_edited("a")
    controller.search_users.assert_not_called()


def test_stale_query_payload_ignored(selector) -> None:
    selector._search.setText("alex w")
    selector._search_completed(
        ExchangeDelegateSearchPayload(
            candidates=(_alex(),),
            query="adele",
            tenant_id=TENANT,
            exchange_epoch=1,
            search_token=1,
        )
    )
    assert selector._results_table.rowCount() == 0


def test_stale_exchange_epoch_payload_ignored(selector) -> None:
    selector._search.setText("alex w")
    selector._search_completed(
        ExchangeDelegateSearchPayload(
            candidates=(_alex(),),
            query="alex w",
            tenant_id=TENANT,
            exchange_epoch=99,
            search_token=1,
        )
    )
    assert selector._results_table.rowCount() == 0


def test_stale_tenant_payload_ignored(selector) -> None:
    selector._search.setText("alex w")
    selector._search_completed(
        ExchangeDelegateSearchPayload(
            candidates=(_alex(),),
            query="alex w",
            tenant_id=TENANT_B,
            exchange_epoch=1,
            search_token=1,
        )
    )
    assert selector._results_table.rowCount() == 0


def test_user_mailbox_selectable() -> None:
    assert delegate_result_selectable(_alex())


def test_shared_mailbox_not_selectable() -> None:
    assert not delegate_result_selectable(
        _alex(recipient_type_details="SharedMailbox")
    )


def test_distribution_group_not_shown(selector) -> None:
    selector._populate_results(
        (
            _alex(recipient_type_details="MailUniversalDistributionGroup"),
            _alex(),
        )
    )
    assert selector._results_table.rowCount() == 1
    assert selector._results_table.item(0, 1).text() == "Alex Wilber"


def test_missing_external_directory_object_id_not_selectable() -> None:
    assert not delegate_result_selectable(_alex(external_directory_object_id=None))


def test_graph_disabled_account_not_selectable() -> None:
    assert not delegate_result_selectable(_alex(account_enabled=False))


def test_unknown_account_still_selectable() -> None:
    assert delegate_result_selectable(_alex(account_enabled=None))
    identity = target_identity_from_delegate(_alex())
    assert identity.user_hints is not None
    assert identity.user_hints.account_enabled is None


def test_checkbox_selects_by_object_id(selector) -> None:
    selector._search.setText("alex w")
    selector._populate_results((_alex(),))
    check = selector._results_table.item(0, 0)
    check.setCheckState(Qt.CheckState.Checked)
    selector._on_result_item_changed(check)
    assert selector._selected_order == [ALEX_ID]
    assert selector.has_confirmed_delegates()


def test_search_change_preserves_selected_alex(selector) -> None:
    selector._selected_order = [ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    selector._populate_results((_alex(display_name="Other"),))
    selector._populate_results(())
    assert ALEX_ID in selector._selected_order
    assert selector.has_confirmed_delegates()


def test_second_delegate_can_be_selected(selector) -> None:
    adele_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    adele = _alex(
        exchange_identity="Adele Vance",
        display_name="Adele Vance",
        primary_smtp_address="AdeleV@contoso.com",
        user_principal_name="AdeleV@contoso.com",
        external_directory_object_id=adele_id,
    )
    selector._populate_results((_alex(), adele))
    for row in (0, 1):
        check = selector._results_table.item(row, 0)
        check.setCheckState(Qt.CheckState.Checked)
        selector._on_result_item_changed(check)
    assert len(selector._selected_order) == 2


def test_duplicate_object_id_not_duplicated_in_targets(selector) -> None:
    selector._selected_order = [ALEX_ID, ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    assert len(selector.build_target_identities()) == 1


def test_page_hidden_stops_debounce(selector) -> None:
    selector._search.setText("alex w")
    selector._on_query_edited("alex w")
    selector.on_page_hidden()
    assert not selector._search_debounce.isActive()
    selector._search_controller.invalidate_pending.assert_called()


def test_live_user_target_identity_uses_object_id() -> None:
    identity = target_identity_from_delegate(_alex())
    assert identity.stable_identifier == ALEX_ID
    assert identity.user_hints is not None
    assert identity.user_hints.object_id == ALEX_ID


def test_bulk_paste_requires_user_read_all(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _exchange_policy(widget)
    _graph_policy(widget, users_read=True)
    row = UpnResolutionRow(
        row_id="r1",
        original_input="AlexW@contoso.com",
        lookup_text="AlexW@contoso.com",
        status=UpnResolutionStatus.EXACT,
        object_id=ALEX_ID,
        display_name="Alex Wilber",
        user_principal_name="AlexW@contoso.com",
        mail="AlexW@contoso.com",
        user_type="Member",
        account_enabled=True,
        message=None,
    )
    batch = UpnResolutionBatch("b", TENANT, 1, (row,))
    widget._bulk_selector._resolve_done(
        UpnResolveCompletedPayload(batch=batch, resolve_token=1)
    )
    widget._bulk_selector._selected_row_ids.add("r1")
    identities = widget.build_target_identities()
    assert len(identities) == 1
    assert identities[0].stable_identifier == ALEX_ID
    assert not widget._paste_toggle.isHidden()
    assert widget._bulk_unavailable.isHidden()


def test_live_and_bulk_dedupe_same_object(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _exchange_policy(widget)
    _graph_policy(widget, users_read=True)
    widget._selected_order = [ALEX_ID]
    widget._selected_users[ALEX_ID] = _alex()
    widget._bulk_selector._batch = UpnResolutionBatch(
        "b",
        TENANT,
        1,
        (
            UpnResolutionRow(
                row_id="r1",
                original_input="AlexW@contoso.com",
                lookup_text="AlexW@contoso.com",
                status=UpnResolutionStatus.EXACT,
                object_id=ALEX_ID,
                display_name="Alex Wilber",
                user_principal_name="AlexW@contoso.com",
                mail="AlexW@contoso.com",
                user_type="Member",
                account_enabled=True,
                message=None,
            ),
        ),
    )
    widget._bulk_selector._selected_row_ids.add("r1")
    assert len(widget.build_target_identities()) == 1


def test_shared_mailbox_view_continue_requires_delegate(qapp) -> None:
    view = SharedMailboxPermissionsView()
    view._stack.setCurrentIndex(WORKFLOW_PAGE_DELEGATES)
    assert not view._delegate_continue.isEnabled()
    view._delegate_selector._selected_order = [ALEX_ID]
    view._delegate_selector._selected_users[ALEX_ID] = _alex()
    view._update_delegate_continue()
    assert view._delegate_continue.isEnabled()
    assert view.workflow_page == WORKFLOW_PAGE_DELEGATES


def _connected_exchange(*, tenant_id: str = TENANT, epoch: int = 7):
    exchange = MagicMock()
    exchange.lifecycle_epoch = epoch
    exchange.state.status = ExchangeSessionStatus.CONNECTED
    exchange.state.bound_graph_tenant_id = tenant_id
    exchange.state.connection.tenant_id = tenant_id
    exchange.ensure_connected_for_tenant.return_value = True
    return exchange


def test_controller_calls_search_delegate_recipients(qapp, monkeypatch) -> None:
    calls: list[tuple[str, int]] = []

    def fake_search(worker, query: str, *, limit: int = 25):
        calls.append((query, limit))
        return (_alex(),)

    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.search_delegate_recipients",
        fake_search,
    )
    exchange = _connected_exchange()
    graph = MagicMock()
    graph.session = None
    controller = ExchangeDelegateSearchController(exchange, graph)
    payloads: list[ExchangeDelegateSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.search_users("alex w")
    for _ in range(50):
        QApplication.processEvents()
        if payloads:
            break
        QTest.qWait(10)
    assert calls == [("alex w", LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS)]
    assert payloads[0].candidates[0].display_name == "Alex Wilber"
    assert payloads[0].exchange_epoch == 7
    assert exchange.worker_client.call_count == 1


def test_controller_enriches_with_graph_user_read_all(qapp, monkeypatch) -> None:
    def fake_search(worker, query: str, *, limit: int = 25):
        return (_alex(),)

    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.search_delegate_recipients",
        fake_search,
    )
    live = LiveUser(
        id=ALEX_ID,
        display_name="Alex Wilber",
        user_principal_name="AlexW@contoso.com",
        mail="AlexW@contoso.com",
        account_enabled=False,
        user_type="Member",
    )
    users = MagicMock()
    users.get.return_value = live
    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.GraphUsers",
        lambda client: users,
    )
    exchange = _connected_exchange()
    graph = MagicMock()
    graph.session = MagicMock(
        tenant_id=TENANT,
        granted_capabilities=frozenset({GraphCapability.USERS_READ}),
    )
    graph.graph_client.return_value = MagicMock()
    controller = ExchangeDelegateSearchController(exchange, graph)
    payloads: list[ExchangeDelegateSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.search_users("alex w")
    for _ in range(50):
        QApplication.processEvents()
        if payloads:
            break
        QTest.qWait(10)
    assert payloads[0].candidates[0].account_enabled is False
    users.get.assert_called_once_with(ALEX_ID)


def test_controller_ignores_stale_epoch(qapp, monkeypatch) -> None:
    def fake_search(worker, query: str, *, limit: int = 25):
        return (_alex(),)

    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.search_delegate_recipients",
        fake_search,
    )
    exchange = _connected_exchange(epoch=1)
    controller = ExchangeDelegateSearchController(exchange, None)
    payloads: list[ExchangeDelegateSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.search_users("alex w")
    exchange.lifecycle_epoch = 2
    for _ in range(30):
        QApplication.processEvents()
        QTest.qWait(10)
    assert payloads == []


def test_selector_exchange_failure_shows_error_not_zero_found(
    qapp, monkeypatch, selector
) -> None:
    def failing_search(worker, query: str, *, limit: int = 25):
        raise ExchangeError("The user does not have sufficient permissions.")

    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.search_delegate_recipients",
        failing_search,
    )
    exchange = _connected_exchange()
    controller = ExchangeDelegateSearchController(exchange, None)
    selector.bind_services(controller, MagicMock())
    _exchange_policy(selector)
    selector._search.setText(ALEX_UPN)
    selector._flush_search()
    for _ in range(50):
        QApplication.processEvents()
        QTest.qWait(10)
    assert "0 user" not in selector._status.text().casefold()
    assert "permission" in selector._status.text().casefold()


def test_graph_unavailable_exchange_connected_search_works(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.search_delegate_recipients",
        lambda worker, query, *, limit=25: (_alex(),),
    )
    exchange = _connected_exchange()
    controller = ExchangeDelegateSearchController(exchange, None)
    payloads: list[ExchangeDelegateSearchPayload] = []
    controller.search_completed.connect(payloads.append)
    controller.search_users("alex w")
    for _ in range(50):
        QApplication.processEvents()
        if payloads:
            break
        QTest.qWait(10)
    assert len(payloads) == 1


def test_powershell_test_auth_cannot_create_permission_plan() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = GraphSession(
        TENANT,
        "Admin",
        "admin@example.test",
        "home",
        frozenset({GraphCapability.SIGN_IN}),
        NOW,
        OperatorIdentity(
            object_id="operator",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        AuthProvider.POWERSHELL_TEST,
    )
    assert session.allows_production_actions is False
    with pytest.raises(ValueError, match="deployment"):
        engine.create_plan(ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS, session)


def test_main_window_propagates_exchange_policy(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    selector = window._exchange_view.shared_mailbox_permissions_view._delegate_selector
    window._exchange_view.shared_mailbox_permissions_view.set_exchange_policy(
        connected=True,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    window._exchange_view.shared_mailbox_permissions_view.set_graph_policy(
        connected=True,
        users_read=False,
        graph_generation=1,
        tenant_id=TENANT,
    )
    assert selector._search.isEnabled()
    assert selector._paste_toggle.isHidden()
    session = GraphSession(
        TENANT,
        "Admin",
        "admin@example.test",
        "home",
        frozenset({GraphCapability.USERS_READ}),
        NOW,
        None,
    )
    connection = GraphConnection(GraphConnectionState.CONNECTED, TENANT, session)
    window._graph_controller.service.connection = connection
    window._update_graph_connection(connection)
    assert not selector._paste_toggle.isHidden()
    window.close()
