"""v0.8 advanced offboarding discovery tests."""

from unittest.mock import MagicMock

from mono365.actions.offboarding_advanced_inventory import AppAssignmentSource
from mono365.graph.errors import GraphNotFoundError, GraphPermissionError
from mono365.graph.offboarding_advanced_read import (
    discover_access_packages,
    discover_eligible_directory_roles,
    discover_enterprise_apps,
    discover_manager,
)

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"


def test_manager_404_no_manager_complete() -> None:
    client = MagicMock()
    client.get.side_effect = GraphNotFoundError(MagicMock())
    manager, complete = discover_manager(client, TARGET)
    assert complete is True
    assert manager is not None and manager.has_manager is False


def test_manager_valid_200() -> None:
    client = MagicMock()
    client.get.return_value = {
        "id": "m1",
        "displayName": "Megan",
        "userPrincipalName": "megan@example.test",
    }
    manager, complete = discover_manager(client, TARGET)
    assert complete is True
    assert manager is not None and manager.has_manager is True


def test_manager_200_missing_id_incomplete() -> None:
    client = MagicMock()
    client.get.return_value = {"displayName": "Broken"}
    manager, complete = discover_manager(client, TARGET)
    assert manager is None
    assert complete is False


def test_manager_permission_failure_incomplete() -> None:
    client = MagicMock()
    client.get.side_effect = GraphPermissionError(MagicMock())
    manager, complete = discover_manager(client, TARGET)
    assert manager is None
    assert complete is False


def test_enterprise_app_direct_vs_inherited() -> None:
    client = MagicMock()

    def fake_pages(_client, path, **kwargs):
        assert kwargs.get("consistency_level_eventual") is True
        return (
            (
                {
                    "id": "a1",
                    "principalId": TARGET,
                    "resourceId": "r1",
                    "resourceDisplayName": "Salesforce",
                },
                {
                    "id": "a2",
                    "principalId": GROUP,
                    "resourceId": "r2",
                    "resourceDisplayName": "ServiceNow",
                },
            ),
            True,
        )

    from unittest.mock import patch

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=fake_pages,
    ):
        items, complete = discover_enterprise_apps(client, TARGET)
    assert complete is True
    assert len(items) == 2
    direct = [i for i in items if i.is_direct]
    inherited = [i for i in items if i.is_group_inherited]
    assert len(direct) == 1 and direct[0].assignment_source is AppAssignmentSource.DIRECT
    assert len(inherited) == 1
    assert inherited[0].assigned_by_group_id == GROUP


def test_enterprise_app_missing_principal_incomplete() -> None:
    client = MagicMock()
    from unittest.mock import patch

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (({"id": "a1", "resourceId": "r1"},), True),
    ):
        _items, complete = discover_enterprise_apps(client, TARGET)
    assert complete is False


def test_access_package_filter_uses_delivered() -> None:
    client = MagicMock()
    captured: dict = {}

    def fake_params(_client, path, *, params, capability):
        captured["params"] = params
        return ((), True)

    from unittest.mock import patch

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=fake_params,
    ):
        discover_access_packages(client, TARGET)
    assert "state eq 'Delivered'" in captured["params"]["$filter"]
    assert "accessPackage" in captured["params"]["$expand"]


def test_access_package_malformed_row_incomplete() -> None:
    client = MagicMock()
    from unittest.mock import patch

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        lambda *_a, **_k: (({"state": "delivered"},), True),
    ):
        items, complete, error = discover_access_packages(client, TARGET)
    assert items == ()
    assert complete is False
    assert error is None


def test_eligible_missing_both_scopes_incomplete() -> None:
    client = MagicMock()
    from unittest.mock import patch

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (
            ({"id": "sched1", "roleDefinitionId": "role-def"},),
            True,
        ),
    ):
        items, complete, _error = discover_eligible_directory_roles(client, TARGET)
    assert items == ()
    assert complete is False


def test_eligible_missing_role_definition_incomplete() -> None:
    client = MagicMock()
    from unittest.mock import patch

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        lambda *_a, **_k: (({"id": "sched1"},), True),
    ):
        items, complete, _error = discover_eligible_directory_roles(client, TARGET)
    assert items == ()
    assert complete is False
