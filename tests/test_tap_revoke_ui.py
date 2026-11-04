"""TAP revoke view safety: stale UPN and session binding."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from mono365.actions.tap_revocation import TapRevokeSessionBinding
from mono365.graph.models import LiveUser
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.ui.views.tap_revoke import TapRevokeView

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _user_a() -> LiveUser:
    return LiveUser(
        id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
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
        method_id="00000000-0000-0000-0000-000000000099",
        created_at=NOW,
        starts_at=NOW,
        lifetime_minutes=60,
        is_usable_once=True,
        is_usable=True,
    )


def _binding(upn: str = "adele@contoso.com") -> TapRevokeSessionBinding:
    return TapRevokeSessionBinding(
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        session_generation=1,
        verified_upn=upn,
    )


def test_upn_edit_clears_verified_tap(qapp) -> None:
    view = TapRevokeView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    view._upn.setText("adele@contoso.com")
    view._user = _user_a()
    view._method = _method()
    view._verified_upn = "adele@contoso.com"
    view._binding = _binding()
    view._apply_metadata(view._method)
    view._sync_buttons()
    assert view._revoke.isEnabled()

    view._upn.setText("bob@contoso.com")

    assert view._user is None
    assert view._method is None
    assert view._binding is None
    assert not view._revoke.isEnabled()
    view.close()


def test_revoke_without_reverify_after_upn_change(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    view = TapRevokeView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    controller = MagicMock()
    view.bind_graph(MagicMock(service=MagicMock()))
    view._controller = controller

    view._upn.setText("adele@contoso.com")
    view._user = _user_a()
    view._method = _method()
    view._verified_upn = "adele@contoso.com"
    view._binding = _binding()
    view._upn.setText("bob@contoso.com")

    view._start_revoke()
    controller.revoke.assert_not_called()
    view.close()


def test_graph_policy_change_invalidates_selection(qapp) -> None:
    view = TapRevokeView()
    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=1,
        operator_object_id=OPERATOR,
    )
    view._user = _user_a()
    view._method = _method()
    view._verified_upn = "adele@contoso.com"
    view._binding = _binding()

    view.set_graph_policy(
        connected=True,
        tap_readwrite=True,
        tenant_id=TENANT,
        graph_generation=2,
        operator_object_id=OPERATOR,
    )

    assert view._method is None
    assert view._binding is None
    view.close()


def test_confirm_dialog_plain_text_injection(qapp) -> None:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QLabel

    from mono365.ui.tap_revoke_confirm_dialog import TapRevokeConfirmDialog

    user = _user_a()
    user = LiveUser(
        id=user.id,
        display_name="<b>Evil</b>",
        user_principal_name="adele<script>@contoso.com",
        mail=user.mail,
        account_enabled=user.account_enabled,
        user_type=user.user_type,
        external_user_state=user.external_user_state,
        on_premises_sync_enabled=user.on_premises_sync_enabled,
        department=user.department,
        company_name=user.company_name,
        job_title=user.job_title,
    )
    dialog = TapRevokeConfirmDialog(user=user, method=_method())
    identity = next(
        label
        for label in dialog.findChildren(QLabel)
        if label.textFormat() == Qt.TextFormat.PlainText and label.text().startswith("User:")
    )
    assert "<b>Evil</b>" in identity.text()
    assert "<script>" in identity.text()
    dialog.close()
