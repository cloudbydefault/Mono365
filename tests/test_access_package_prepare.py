"""Access Package scope preparation."""

from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.access_package_management import AccessPackageManagementTarget
from mono365.actions.access_package_management_prepare import (
    build_access_package_management_scope,
)
from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
)
from mono365.graph.access_packages import (
    AccessPackageAssignmentInfo,
    AccessPackageCatalogRow,
    AccessPackageInfo,
    AccessPackageParsedPolicy,
)

TENANT = "tenant"
USER1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PKG = "package-1"
PKG_REMOVE = "package-2"
POLICY = "policy-1"


def _direct_policy_record() -> dict[str, object]:
    return {
        "id": POLICY,
        "displayName": "Direct",
        "allowedTargetScope": "notSpecified",
        "specificAllowedTargets": [],
        "requestorSettings": {
            "enableTargetsToSelfAddAccess": False,
            "enableOnBehalfRequestorsToAddAccess": False,
        },
        "requestApprovalSettings": {"isApprovalRequiredForAdd": False},
        "questions": [],
    }


def _catalog_row(
    package_id: str = PKG,
    *,
    display_name: str = "Package",
) -> AccessPackageCatalogRow:
    policy = AccessPackageParsedPolicy(
        policy_id=POLICY,
        display_name="Direct",
        access_package_id=package_id,
        policy_record=_direct_policy_record(),
        expiration_summary=None,
    )
    return AccessPackageCatalogRow(
        package=AccessPackageInfo(package_id, display_name, False),
        policies=(policy,),
    )


def _target(user_id: str = USER1, name: str = "User") -> AccessPackageManagementTarget:
    return AccessPackageManagementTarget(user_id, name, f"{name}@x.com")


def _live_user(user_id: str, name: str):
    live = MagicMock()
    live.id = user_id
    live.display_name = name
    live.user_principal_name = f"{name}@x.com"
    return live


def test_duplicate_target_rejected() -> None:
    users = MagicMock()
    client = MagicMock()
    with pytest.raises(ValueError, match="Duplicate user target"):
        build_access_package_management_scope(
            tenant_id=TENANT,
            users=users,
            client=client,
            targets=(_target(), _target()),
            assign_keys=((PKG, POLICY),),
            remove_package_ids=(),
        )


def test_single_catalog_fetch_for_assign_and_remove() -> None:
    users = MagicMock()
    users.get.return_value = _live_user(USER1, "User")
    client = MagicMock()
    fetch_calls = 0

    def fake_catalog(_client):
        nonlocal fetch_calls
        fetch_calls += 1
        return (
            (
                _catalog_row(PKG),
                _catalog_row(PKG_REMOVE, display_name="Remove pkg"),
            ),
            True,
        )

    delivered = ()

    with patch(
        "mono365.actions.access_package_management_prepare.fetch_all_access_package_catalog_rows",
        side_effect=fake_catalog,
    ), patch(
        "mono365.actions.access_package_management_prepare.discover_delivered_assignments_for_user",
        return_value=(delivered, True, None),
    ):
        build_access_package_management_scope(
            tenant_id=TENANT,
            users=users,
            client=client,
            targets=(_target(),),
            assign_keys=((PKG, POLICY),),
            remove_package_ids=(PKG_REMOVE,),
        )
    assert fetch_calls == 1


def test_remove_absent_preview_counts() -> None:
    users = MagicMock()
    users.get.return_value = _live_user(USER1, "User")
    client = MagicMock()
    with patch(
        "mono365.actions.access_package_management_prepare.fetch_all_access_package_catalog_rows",
        return_value=((_catalog_row(),), True),
    ), patch(
        "mono365.actions.access_package_management_prepare.discover_delivered_assignments_for_user",
        return_value=([], True, None),
    ):
        scope = build_access_package_management_scope(
            tenant_id=TENANT,
            users=users,
            client=client,
            targets=(_target(),),
            assign_keys=(),
            remove_package_ids=(PKG,),
        )
    assert scope.target_previews[0].remove_already_absent == 1
    assert scope.remove_assignments_by_target[0].assignments == ()


def test_one_delivered_assignment_frozen() -> None:
    users = MagicMock()
    users.get.return_value = _live_user(USER1, "User")
    client = MagicMock()
    delivered = (
        AccessPackageAssignmentInfo(
            "assign-1",
            PKG,
            "Package",
            POLICY,
            "Direct",
            "delivered",
        ),
    )
    with patch(
        "mono365.actions.access_package_management_prepare.fetch_all_access_package_catalog_rows",
        return_value=((_catalog_row(),), True),
    ), patch(
        "mono365.actions.access_package_management_prepare.discover_delivered_assignments_for_user",
        return_value=(delivered, True, None),
    ):
        scope = build_access_package_management_scope(
            tenant_id=TENANT,
            users=users,
            client=client,
            targets=(_target(),),
            assign_keys=(),
            remove_package_ids=(PKG,),
        )
    frozen = scope.remove_assignments_by_target[0].assignments[0]
    assert frozen.assignment_id == "assign-1"
    assert frozen.access_package_id == PKG


def test_duplicate_delivered_assignments_blocked() -> None:
    users = MagicMock()
    users.get.return_value = _live_user(USER1, "User")
    client = MagicMock()
    delivered = (
        AccessPackageAssignmentInfo("a1", PKG, "Package", None, None, "delivered"),
        AccessPackageAssignmentInfo("a2", PKG, "Package", None, None, "delivered"),
    )
    with patch(
        "mono365.actions.access_package_management_prepare.fetch_all_access_package_catalog_rows",
        return_value=((_catalog_row(),), True),
    ), patch(
        "mono365.actions.access_package_management_prepare.discover_delivered_assignments_for_user",
        return_value=(delivered, True, None),
    ):
        with pytest.raises(ValueError, match="Multiple delivered"):
            build_access_package_management_scope(
                tenant_id=TENANT,
                users=users,
                client=client,
                targets=(_target(),),
                assign_keys=(),
                remove_package_ids=(PKG,),
            )


def test_policy_no_longer_direct_blocked() -> None:
    users = MagicMock()
    users.get.return_value = _live_user(USER1, "User")
    client = MagicMock()
    bad_policy = dict(_direct_policy_record())
    bad_policy["requestApprovalSettings"] = {"isApprovalRequiredForAdd": True}
    row = AccessPackageCatalogRow(
        package=AccessPackageInfo(PKG, "Package", False),
        policies=(
            AccessPackageParsedPolicy(
                POLICY,
                "Direct",
                PKG,
                bad_policy,
                None,
            ),
        ),
    )
    with patch(
        "mono365.actions.access_package_management_prepare.fetch_all_access_package_catalog_rows",
        return_value=((row,), True),
    ), patch(
        "mono365.actions.access_package_management_prepare.discover_delivered_assignments_for_user",
        return_value=([], True, None),
    ):
        with pytest.raises(ValueError, match="cannot be used"):
            build_access_package_management_scope(
                tenant_id=TENANT,
                users=users,
                client=client,
                targets=(_target(),),
                assign_keys=((PKG, POLICY),),
                remove_package_ids=(),
            )


def test_catalog_search_preserves_policies() -> None:
    from mono365.graph.access_packages import parse_catalog_row

    row = {
        "id": PKG,
        "displayName": "Package",
        "assignmentPolicies": [_direct_policy_record()],
    }
    parsed = parse_catalog_row(row)
    assert parsed is not None
    assert len(parsed.policies) == 1
    assert parsed.policies[0].policy_id == POLICY
    assert (
        classify_assignment_policy(parsed.policies[0].policy_record)
        is AccessPackagePolicyKind.DIRECT_ASSIGNMENT
    )


def test_delivered_assignment_missing_package_id_incomplete() -> None:
    from mono365.graph.access_packages import discover_delivered_assignments_for_user

    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_access_package_assignment_pages",
        return_value=(
            (
                {
                    "id": "a1",
                    "state": "Delivered",
                    "accessPackage": {"displayName": "No Id"},
                },
            ),
            True,
        ),
    ):
        items, complete, error = discover_delivered_assignments_for_user(
            client,
            USER1,
        )
    assert items == ()
    assert complete is False
    assert error is None
