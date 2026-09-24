from pathlib import Path

import pytest

from mono365.core.deployment import (
    DeploymentConfig,
    DeploymentConfigStore,
    graph_configuration_from,
)
from mono365.graph.models import GraphConfiguration


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"


def test_missing_deployment_config_returns_none(tmp_path: Path) -> None:
    assert DeploymentConfigStore(tmp_path / "deployment.json").load() is None


def test_valid_deployment_round_trip(tmp_path: Path) -> None:
    store = DeploymentConfigStore(tmp_path / "deployment.json")
    expected = DeploymentConfig(
        TENANT,
        CLIENT,
        organization_name="Example Corp",
    )
    store.save(expected)
    loaded = store.load()
    assert loaded == expected
    raw = store.path.read_text(encoding="utf-8")
    assert "access_token" not in raw
    assert "client_secret" not in raw


def test_organization_name_is_optional(tmp_path: Path) -> None:
    store = DeploymentConfigStore(tmp_path / "deployment.json")
    store.save(DeploymentConfig(TENANT, CLIENT))
    assert store.load().organization_name is None


def test_invalid_tenant_or_client_guid_rejected() -> None:
    with pytest.raises(ValueError, match="tenant"):
        DeploymentConfig("not-a-guid", CLIENT)
    with pytest.raises(ValueError, match="client"):
        DeploymentConfig(TENANT, "not-a-guid")


def test_invalid_json_file_raises(tmp_path: Path) -> None:
    path = tmp_path / "deployment.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Could not read deployment"):
        DeploymentConfigStore(path).load()


def test_graph_configuration_from_deployment() -> None:
    deployment = DeploymentConfig(TENANT, CLIENT)
    assert graph_configuration_from(deployment) == GraphConfiguration(TENANT, CLIENT)
    assert graph_configuration_from(None) is None
