"""Bulk user selector widget tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.graph.models import LiveUser
from mono365.tools.upn_bulk_suggestions import UpnBulkSuggestionBatch
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    row_from_live_user,
)
from mono365.ui.bulk_user_selector import BulkUserSelectorWidget, target_identity_from_row
from mono365.ui.upn_resolver_state import (
    UpnBulkApplyCompletedPayload,
    UpnBulkSuggestionCompletedPayload,
    UpnResolveCompletedPayload,
)

TENANT = "11111111-1111-4111-8111-111111111111"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _live() -> LiveUser:
    return LiveUser(
        id=USER,
        display_name="Adele Vance",
        user_principal_name="adele@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _batch(*rows: UpnResolutionRow) -> UpnResolutionBatch:
    return UpnResolutionBatch(
        batch_id="b1",
        tenant_id=TENANT,
        graph_generation=1,
        rows=tuple(rows),
    )


def test_target_identity_from_row(qapp) -> None:
    row = row_from_live_user("r1", "Adele", _live(), status=UpnResolutionStatus.EXACT)
    identity = target_identity_from_row(row)
    assert identity.user_hints is not None
    assert identity.user_hints.object_id == USER
    assert identity.source_family == "access.manage_group_memberships"


def test_exact_resolve_enables_selection(qapp) -> None:
    widget = BulkUserSelectorWidget()
    widget.bind_controller(MagicMock())
    widget.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    row = row_from_live_user("r1", "Adele", _live(), status=UpnResolutionStatus.EXACT)
    widget._resolve_done(UpnResolveCompletedPayload(batch=_batch(row), resolve_token=1))
    assert widget.has_confirmed_selected_users()
    assert widget.selected_action_user_count() == 1


def test_duplicate_object_id_counts_once(qapp) -> None:
    widget = BulkUserSelectorWidget()
    row1 = row_from_live_user("r1", "Adele", _live(), status=UpnResolutionStatus.EXACT)
    row2 = row_from_live_user(
        "r2",
        "adele@contoso.com",
        _live(),
        status=UpnResolutionStatus.EXACT,
    )
    widget._resolve_done(
        UpnResolveCompletedPayload(batch=_batch(row1, row2), resolve_token=1)
    )
    assert widget.selected_action_user_count() == 1
    assert "r2" in widget._duplicate_row_ids
    identities = widget.build_target_identities()
    assert len(identities) == 1


def test_bulk_apply_adds_assisted_user(qapp) -> None:
    widget = BulkUserSelectorWidget()
    unresolved = UpnResolutionRow(
        row_id="r1",
        original_input="adel va",
        lookup_text="adel va",
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=None,
    )
    assisted = row_from_live_user(
        "r1", "adel va", _live(), status=UpnResolutionStatus.ASSISTED
    )
    batch = _batch(unresolved)
    widget._batch = batch
    widget._bulk_apply_busy = True
    widget._bulk_apply_done(
        UpnBulkApplyCompletedPayload(
            batch=_batch(assisted),
            batch_id=batch.batch_id,
            tenant_id=TENANT,
            graph_generation=1,
            bulk_apply_token=1,
            applied_row_ids=frozenset({"r1"}),
            failed_messages={},
        )
    )
    assert widget.selected_action_user_count() == 1


def test_stale_bulk_suggestion_ignored(qapp) -> None:
    widget = BulkUserSelectorWidget()
    row = UpnResolutionRow(
        row_id="r1",
        original_input="x",
        lookup_text="x",
        status=UpnResolutionStatus.UNRESOLVED,
        object_id=None,
        display_name=None,
        user_principal_name=None,
        mail=None,
        user_type=None,
        account_enabled=None,
        message=None,
    )
    widget._batch = _batch(row)
    widget._bulk_suggestion_done(
        UpnBulkSuggestionCompletedPayload(
            batch_id="other",
            tenant_id=TENANT,
            graph_generation=1,
            bulk_search_token=1,
            suggestion_batch=UpnBulkSuggestionBatch(
                batch_id="other",
                tenant_id=TENANT,
                graph_generation=1,
                suggestions=(),
            ),
        )
    )
    assert widget._suggestion_batch is None


def test_stale_bulk_apply_ignored(qapp) -> None:
    widget = BulkUserSelectorWidget()
    row = row_from_live_user("r1", "A", _live(), status=UpnResolutionStatus.EXACT)
    widget._batch = _batch(row)
    widget._bulk_apply_busy = True
    widget._bulk_apply_done(
        UpnBulkApplyCompletedPayload(
            batch=_batch(row),
            batch_id="wrong",
            tenant_id=TENANT,
            graph_generation=1,
            bulk_apply_token=1,
            applied_row_ids=frozenset({"r1"}),
            failed_messages={},
        )
    )
    assert widget._bulk_apply_busy is True


def test_clear_resets_state(qapp) -> None:
    widget = BulkUserSelectorWidget()
    row = row_from_live_user("r1", "Adele", _live(), status=UpnResolutionStatus.EXACT)
    widget._resolve_done(UpnResolveCompletedPayload(batch=_batch(row), resolve_token=1))
    widget.clear_all()
    assert not widget.has_confirmed_selected_users()
    assert widget._batch is None


def test_tenant_change_marks_stale(qapp) -> None:
    widget = BulkUserSelectorWidget()
    widget.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    row = row_from_live_user("r1", "A", _live(), status=UpnResolutionStatus.EXACT)
    widget._resolve_done(UpnResolveCompletedPayload(batch=_batch(row), resolve_token=1))
    widget.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id="22222222-2222-4222-8222-222222222222",
    )
    assert widget._batch_stale
    assert widget.selected_action_user_count() == 0
