#!/usr/bin/env python3
"""Screenshots for UAT Fix 2: Compare User Groups membership colors."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "uat-fix-compare-groups"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from mono365.actions.offboarding_groups import classify_group  # noqa: E402
from mono365.graph.models import LiveUser  # noqa: E402
from mono365.resources import configure_application_icon  # noqa: E402
from mono365.tools.group_compare import compare_group_memberships, membership_set_from_live  # noqa: E402
from mono365.ui.group_compare_state import CompareCompletedPayload, GroupCompareController  # noqa: E402
from mono365.ui.theme import apply_theme  # noqa: E402
from mono365.ui.views.compare_user_groups import CompareUserGroupsView  # noqa: E402


def _grab(widget, application, name: str) -> None:
    application.processEvents()
    pixmap = widget.grab()
    target = OUT / name
    pixmap.save(str(target), "PNG")
    print(f"{target.name} {pixmap.width()}x{pixmap.height()}")


def _live(object_id: str, name: str, upn: str) -> LiveUser:
    return LiveUser(
        id=object_id,
        display_name=name,
        user_principal_name=upn,
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _synthetic_result():
    groups_u1 = (
        classify_group(
            {
                "id": "11111111-1111-4111-8111-111111111101",
                "displayName": "Finance Analysts",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
        classify_group(
            {
                "id": "22222222-2222-4222-8222-222222222222",
                "displayName": "Project Orion",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
        classify_group(
            {
                "id": "33333333-3333-4333-8333-333333333333",
                "displayName": "Shared All-Staff",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
        classify_group(
            {
                "id": "44444444-4444-4444-8444-444444444444",
                "displayName": "Dynamic Sales",
                "membershipRule": "user.department -eq 'Sales'",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
    )
    groups_u2 = (
        classify_group(
            {
                "id": "33333333-3333-4333-8333-333333333333",
                "displayName": "Shared All-Staff",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
        classify_group(
            {
                "id": "55555555-5555-4555-8555-555555555555",
                "displayName": "Marketing Leads",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
        classify_group(
            {
                "id": "66666666-6666-4666-8666-666666666666",
                "displayName": "Seattle Office",
                "securityEnabled": True,
                "mailEnabled": False,
                "groupTypes": [],
            }
        ),
    )
    u1 = membership_set_from_live(
        _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Adele Vance", "adele@contoso.com"),
        groups_u1,
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Alex Wilber", "alex@contoso.com"),
        groups_u2,
        membership_complete=True,
        metadata_complete=True,
    )
    return compare_group_memberships(u1, u2)


def _load_view(application: QApplication) -> CompareUserGroupsView:
    view = CompareUserGroupsView()
    session = MagicMock()
    session.tenant_id = "11111111-1111-4111-8111-111111111111"
    graph = MagicMock(session=session)
    view.bind_services(graph, GroupCompareController(MagicMock(session=session)))
    view.set_session_copy_policy(
        allows_production=True,
        graph_copy_available=True,
        exchange_copy_available=False,
        graph_generation=1,
    )
    view.set_graph_connected(True)
    view._user1.set_resolved(
        _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Adele Vance", "adele@contoso.com"),
        input_token="adele",
    )
    view._user2.set_resolved(
        _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Alex Wilber", "alex@contoso.com"),
        input_token="alex",
    )
    view._compare_done(
        CompareCompletedPayload(
            result=_synthetic_result(),
            graph_generation=1,
            tenant_id=session.tenant_id,
            user1_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            user2_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            compare_token=1,
        )
    )
    return view


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    application = QApplication.instance() or QApplication(sys.argv)
    application.setApplicationName("Mono365")
    configure_application_icon(application)
    apply_theme(application)

    view = _load_view(application)
    view.resize(1440, 900)
    view.show()
    view._filter.setCurrentText("Differences")
    view._apply_filter("Differences")
    application.processEvents()
    _grab(view, application, "compare-user1-extra-groups-1440x900.png")

    view._filter.setCurrentText("All")
    view._apply_filter("All")
    application.processEvents()
    _grab(view, application, "compare-common-and-restricted-1440x900.png")

    view._filter.setCurrentText("Common")
    view._apply_filter("Common")
    application.processEvents()
    _grab(view, application, "compare-common-memberships-1440x900.png")

    view.resize(1050, 700)
    view._filter.setCurrentText("Differences")
    view._apply_filter("Differences")
    application.processEvents()
    _grab(view, application, "compare-differences-1050x700.png")
    view.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
