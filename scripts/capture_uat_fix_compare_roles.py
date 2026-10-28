#!/usr/bin/env python3
"""Screenshots for UAT Fix 3: Compare Entra Roles colors."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "uat-fix-compare-roles"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from mono365.graph.models import LiveUser  # noqa: E402
from mono365.resources import configure_application_icon  # noqa: E402
from mono365.tools.role_compare import (  # noqa: E402
    EntraRoleComparisonResult,
    EntraRoleComparisonRow,
    EntraRoleKey,
    EntraRoleState,
    RolePresence,
    UserEntraRoleDiscovery,
    discovery_from_live,
)
from mono365.ui.role_compare_state import (  # noqa: E402
    EntraRoleCompareController,
    RoleCompareCompletedPayload,
)
from mono365.ui.theme import apply_theme  # noqa: E402
from mono365.ui.views.compare_entra_roles import CompareEntraRolesView  # noqa: E402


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


def _discovery(live: LiveUser, *, active_complete: bool = True, eligible_complete: bool = True) -> UserEntraRoleDiscovery:
    return discovery_from_live(
        live,
        active_roles=(),
        eligible_roles=(),
        active_complete=active_complete,
        eligible_complete=eligible_complete,
        active_error=None,
        eligible_error=None,
    )


def _full_result() -> EntraRoleComparisonResult:
    u1 = _discovery(_live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Adele Vance", "adele@contoso.com"))
    u2 = _discovery(_live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Alex Wilber", "alex@contoso.com"))
    reader = "11111111-1111-4111-8111-111111111101"
    helpdesk = "22222222-2222-4222-8222-222222222222"
    pim = "33333333-3333-4333-8333-333333333333"
    rows = (
        EntraRoleComparisonRow(
            key=EntraRoleKey(reader, EntraRoleState.ACTIVE, "/", ""),
            display_name="Global Reader",
            state=EntraRoleState.ACTIVE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MEMBER,
        ),
        EntraRoleComparisonRow(
            key=EntraRoleKey(helpdesk, EntraRoleState.ACTIVE, "/", ""),
            display_name="Helpdesk Administrator",
            state=EntraRoleState.ACTIVE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MISSING,
        ),
        EntraRoleComparisonRow(
            key=EntraRoleKey(pim, EntraRoleState.ELIGIBLE, "/", ""),
            display_name="Privileged Role Administrator",
            state=EntraRoleState.ELIGIBLE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MISSING,
            user2_present=RolePresence.MEMBER,
        ),
        EntraRoleComparisonRow(
            key=EntraRoleKey(
                "44444444-4444-4444-8444-444444444444",
                EntraRoleState.ELIGIBLE,
                "/",
                "",
            ),
            display_name="Security Operator",
            state=EntraRoleState.ELIGIBLE,
            scope_label="Tenant",
            scope_tooltip="directoryScopeId: /",
            user1_present=RolePresence.MEMBER,
            user2_present=RolePresence.MISSING,
        ),
    )
    return EntraRoleComparisonResult(
        user1=u1,
        user2=u2,
        rows=rows,
        common_count=1,
        only_user1_count=2,
        only_user2_count=1,
        active_row_count=2,
        eligible_row_count=2,
        active_lane_complete=True,
        eligible_lane_complete=True,
        status_messages=(),
    )


def _incomplete_result() -> EntraRoleComparisonResult:
    u1 = _discovery(
        _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Adele Vance", "adele@contoso.com"),
        active_complete=False,
    )
    u2 = _discovery(_live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Alex Wilber", "alex@contoso.com"))
    return EntraRoleComparisonResult(
        user1=u1,
        user2=u2,
        rows=(),
        common_count=0,
        only_user1_count=0,
        only_user2_count=0,
        active_row_count=0,
        eligible_row_count=0,
        active_lane_complete=False,
        eligible_lane_complete=True,
        status_messages=(
            "Active-role comparison incomplete: Active role discovery did not complete.",
        ),
    )


def _load_view(application: QApplication, result: EntraRoleComparisonResult) -> CompareEntraRolesView:
    view = CompareEntraRolesView()
    session = MagicMock(tenant_id="11111111-1111-4111-8111-111111111111")
    graph = MagicMock(session=session)
    view.bind_services(graph, EntraRoleCompareController(graph))
    view.set_graph_policy(
        connected=True,
        active_read=True,
        eligible_read=True,
        graph_generation=1,
    )
    view._user1.set_resolved(
        _live("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Adele Vance", "adele@contoso.com"),
        input_token="adele",
    )
    view._user2.set_resolved(
        _live("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Alex Wilber", "alex@contoso.com"),
        input_token="alex",
    )
    view._compare_done(
        RoleCompareCompletedPayload(
            result=result,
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

    view = _load_view(application, _full_result())
    view.resize(1440, 900)
    view.show()
    application.processEvents()
    _grab(view, application, "compare-roles-differences-1440x900.png")

    view._difference_filter.setCurrentText("Common")
    view._apply_filters()
    application.processEvents()
    _grab(view, application, "compare-roles-common-1440x900.png")

    view._difference_filter.setCurrentText("All")
    view._state_filter.setCurrentText("Eligible")
    view._apply_filters()
    application.processEvents()
    _grab(view, application, "compare-roles-eligible-lane-1440x900.png")

    incomplete = _load_view(application, _incomplete_result())
    incomplete.resize(1440, 900)
    incomplete.show()
    application.processEvents()
    _grab(incomplete, application, "compare-roles-incomplete-active-1440x900.png")

    view.resize(1050, 700)
    view._difference_filter.setCurrentText("Differences")
    view._state_filter.setCurrentText("Active + Eligible")
    view._apply_filters()
    application.processEvents()
    _grab(view, application, "compare-roles-differences-1050x700.png")

    view.close()
    incomplete.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
