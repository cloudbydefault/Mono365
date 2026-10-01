"""Exchange shared mailbox delegate live search and Graph policy."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnection, GraphConnectionState, GraphSession, LiveUser
from mono365.ui.exchange_delegate_search_state import (
    LIVE_EXCHANGE_DELEGATE_SEARCH_DEBOUNCE_MS,
    LIVE_EXCHANGE_DELEGATE_SEARCH_MAX_RESULTS,
    ExchangeDelegateSearchController,
    ExchangeDelegateSearchPayload,
)
from mono365.ui.exchange_delegate_selector import (
    ExchangeDelegateSelectorWidget,
    delegate_user_selectable,
    target_identity_from_live_user,
)
from mono365.ui.main_window import MainWindow
from mono365.ui.views.shared_mailbox_permissions import SharedMailboxPermissionsView
from mono365.tools.upn_resolver import UpnResolutionRow, UpnResolutionStatus
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload, UpnResolutionBatch

TENANT = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"
ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _alex(**kwargs) -> LiveUser:
    defaults = {
        "id": ALEX_ID,
        "display_name": "Alex Wilber",
        "user_principal_name": "AlexW@contoso.com",
        "mail": "AlexW@contoso.com",
        "account_enabled": True,
        "user_type": "Member",
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _policy(
    widget: ExchangeDelegateSelectorWidget,
    *,
    connected: bool = True,
    users_read: bool = True,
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
    controller = MagicMock()
    widget.bind_services(controller, MagicMock())
    _policy(widget)
    return widget


def test_graph_connected_and_users_read_enables_search(selector) -> None:
    assert selector._search.isEnabled()


def test_graph_disconnected_disables_search(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _policy(widget, connected=False)
    assert not widget._search.isEnabled()
    assert widget._selected_order == []


def test_users_read_absent_disables_search(qapp) -> None:
    widget = ExchangeDelegateSelectorWidget()
    widget.bind_services(MagicMock(), MagicMock())
    _policy(widget, users_read=False)
    assert not widget._search.isEnabled()


def test_generation_change_clears_selection(selector) -> None:
    selector._selected_order = [ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    _policy(selector, graph_generation=2)
    assert selector._selected_order == []


def test_tenant_change_clears_selection(selector) -> None:
    selector._selected_order = [ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    _policy(selector, tenant_id=TENANT_B)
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
            graph_generation=1,
            search_token=1,
        )
    )
    assert selector._results_table.rowCount() == 0


def test_stale_generation_payload_ignored(selector) -> None:
    selector._search.setText("alex w")
    selector._search_completed(
        ExchangeDelegateSearchPayload(
            candidates=(_alex(),),
            query="alex w",
            tenant_id=TENANT,
            graph_generation=99,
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
            graph_generation=1,
            search_token=1,
        )
    )
    assert selector._results_table.rowCount() == 0


def test_disabled_user_not_selectable() -> None:
    assert not delegate_user_selectable(_alex(account_enabled=False))


def test_alex_selectable() -> None:
    assert delegate_user_selectable(_alex())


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
    adele = _alex(
        id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        display_name="Adele Vance",
        user_principal_name="AdeleV@contoso.com",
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


def test_live_user_target_identity_shape() -> None:
    identity = target_identity_from_live_user(_alex())
    assert identity.stable_identifier == ALEX_ID
    assert identity.user_hints is not None
    assert identity.user_hints.object_id == ALEX_ID


def test_bulk_paste_still_resolves_delegate(qapp) -> None:
    from mono365.ui.bulk_user_selector import BulkUserSelectorWidget

    widget = ExchangeDelegateSelectorWidget()
    bulk = MagicMock()
    widget.bind_services(MagicMock(), bulk)
    _policy(widget)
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


def test_live_and_bulk_dedupe_same_object(selector) -> None:
    selector._selected_order = [ALEX_ID]
    selector._selected_users[ALEX_ID] = _alex()
    selector._bulk_selector._batch = UpnResolutionBatch(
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
    selector._bulk_selector._selected_row_ids.add("r1")
    assert len(selector.build_target_identities()) == 1


def test_shared_mailbox_view_continue_requires_delegate(qapp) -> None:
    view = SharedMailboxPermissionsView()
    view._stack.setCurrentIndex(1)
    assert not view._delegate_continue.isEnabled()
    view._delegate_selector._selected_order = [ALEX_ID]
    view._delegate_selector._selected_users[ALEX_ID] = _alex()
    view._update_delegate_continue()
    assert view._delegate_continue.isEnabled()


def test_controller_find_assisted_candidates_limit(qapp, monkeypatch) -> None:
    graph = MagicMock()
    graph.generation = 1
    graph.session = MagicMock(tenant_id=TENANT)
    graph.graph_client.return_value = MagicMock()
    calls: list[tuple[str, int]] = []

    def fake_find(self, query: str, *, limit: int = 25):
        calls.append((query, limit))
        return (_alex(),)

    monkeypatch.setattr(
        "mono365.ui.exchange_delegate_search_state.GraphUsers.find_assisted_candidates",
        fake_find,
    )
    controller = ExchangeDelegateSearchController(graph)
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


def test_main_window_propagates_graph_policy_to_exchange(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    selector = window._exchange_view.shared_mailbox_permissions_view._delegate_selector
    session = GraphSession(
        TENANT,
        "Admin",
        "admin@example.test",
        "home",
        frozenset({GraphCapability.USERS_READ}),
        __import__("datetime").datetime(2026, 10, 1, 12, 0),
        None,
    )
    connection = GraphConnection(GraphConnectionState.CONNECTED, TENANT, session)
    window._graph_controller.service.connection = connection
    window._update_graph_connection(connection)
    assert selector._search.isEnabled()
    window.close()
