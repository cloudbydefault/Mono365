"""Remove-side union model for Manage Access Packages."""

from datetime import datetime, timezone
from pathlib import Path

from mono365.graph.access_packages import AccessPackageAssignmentInfo
from mono365.targets.models import TargetIdentity, TargetType
from mono365.ui.access_package_management_state import build_remove_union_rows

U1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
U2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PKG_A = "package-a"
PKG_B = "package-b"


def _user(user_id: str, name: str) -> TargetIdentity:
    return TargetIdentity(
        target_type=TargetType.USER,
        stable_identifier=user_id,
        display_label=name,
        primary_identifier=f"{name.lower()}@contoso.com",
        source_family="test",
        source_snapshot=Path("."),
        captured_at=datetime.now(timezone.utc),
    )


def _assignment(
    assignment_id: str,
    package_id: str,
    name: str,
    *,
    policy: str | None = "policy-1",
    policy_name: str | None = "Initial Policy",
) -> AccessPackageAssignmentInfo:
    return AccessPackageAssignmentInfo(
        assignment_id=assignment_id,
        access_package_id=package_id,
        package_display_name=name,
        policy_id=policy,
        policy_display_name=policy_name,
        state="delivered",
    )


def test_union_counts_u1_ab_u2_a() -> None:
    users = (_user(U1, "U1"), _user(U2, "U2"))
    per_user = {
        U1: (
            _assignment("a1", PKG_A, "Package A"),
            _assignment("b1", PKG_B, "Package B"),
        ),
        U2: (_assignment("a2", PKG_A, "Package A"),),
    }
    rows = build_remove_union_rows(users, per_user)
    by_id = {row.access_package_id: row for row in rows}
    assert by_id[PKG_A].assigned_user_count == 2
    assert by_id[PKG_A].selected_user_count == 2
    assert by_id[PKG_B].assigned_user_count == 1
    assert by_id[PKG_B].selected_user_count == 2


def test_union_order_deterministic() -> None:
    users = (_user(U1, "U1"), _user(U2, "U2"))
    per_user = {
        U1: (_assignment("b1", PKG_B, "Package B"),),
        U2: (_assignment("a2", PKG_A, "Package A"),),
    }
    rows = build_remove_union_rows(users, per_user)
    assert [row.access_package_id for row in rows] == [PKG_A, PKG_B]


def test_multiple_policies_label() -> None:
    users = (_user(U1, "U1"), _user(U2, "U2"))
    per_user = {
        U1: (_assignment("a1", PKG_A, "Package A", policy_name="Direct Policy"),),
        U2: (
            _assignment("a2", PKG_A, "Package A", policy_name="Initial Policy"),
        ),
    }
    rows = build_remove_union_rows(users, per_user)
    assert rows[0].policy_summary == "Multiple policies"
    assert "U1" in rows[0].policy_tooltip or "Direct" in rows[0].policy_tooltip


def test_duplicate_delivered_assignment_ambiguous() -> None:
    users = (_user(U1, "U1"),)
    per_user = {
        U1: (
            _assignment("a1", PKG_A, "Package A"),
            _assignment("a2", PKG_A, "Package A"),
        ),
    }
    rows = build_remove_union_rows(users, per_user)
    assert len(rows) == 1
    assert rows[0].ambiguous is True
