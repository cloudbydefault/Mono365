"""Access package Action Center preview formatting."""

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
    AccessPackagePolicyKind,
    AccessPackageRemoveItem,
    AccessPackageTargetAssignments,
    AccessPackageTargetPreview,
)
from mono365.actions.access_package_management_preview import (
    format_access_package_management_preview_summary,
)

U1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
U2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def test_preview_summary_includes_ordering_note() -> None:
    scope = AccessPackageManagementScope(
        tenant_id="t",
        targets=(
            AccessPackageManagementTarget(U1, "Alex Wilber", "alex@test"),
            AccessPackageManagementTarget(U2, "Adele Vance", "adele@test"),
        ),
        assign_items=(
            AccessPackageAssignItem(
                "pkg1",
                "PA_RM_FLOA",
                "pol1",
                "Initial Policy",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
            AccessPackageAssignItem(
                "pkg2",
                "PA_FINANCE",
                "pol2",
                "Direct Assignment",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
        ),
        remove_items=(AccessPackageRemoveItem("pkg-old", "PA_OLD"),),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(U1, ()),
            AccessPackageTargetAssignments(U2, ()),
        ),
        target_previews=(
            AccessPackageTargetPreview(U1, "Alex Wilber", 2, 0, 1, 0),
            AccessPackageTargetPreview(U2, "Adele Vance", 1, 1, 0, 1),
        ),
    )
    text = format_access_package_management_preview_summary(scope)
    assert "Users: 2" in text
    assert "Assign packages: 2" in text
    assert "Remove packages: 1" in text
    assert "Assignments run first for all users, then removals." in text
    assert "PA_RM_FLOA" in text
    assert "PA_OLD" in text
    assert "Alex Wilber" in text
