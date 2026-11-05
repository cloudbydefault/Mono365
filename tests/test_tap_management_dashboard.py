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
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=2,
        operator_object_id=OPERATOR,
    )
    assert view._resolved_user is None
    view.close()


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
    view.close()
