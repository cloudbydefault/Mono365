"""Persistent Teams TAP sharing authorization store and policy."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.tap_sharing import send_tap_share_message
from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStore
from mono365.teams.tap_sharing_policy import (
    TapSharingAuthorizationSource,
    TeamsTapSharingPolicyError,
    evaluate_tap_sharing_authorization,
    real_tap_teams_transmission_allowed,
    require_real_tap_teams_transmission_allowed,
)

TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"
OPERATOR_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OPERATOR_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
_UNSET_OPERATOR = object()


@pytest.fixture
def auth_store(tmp_path: Path) -> TapSharingAuthorizationStore:
    return TapSharingAuthorizationStore(tmp_path / "teams_tap_sharing_authorization.json")


@pytest.fixture(autouse=True)
def clear_legacy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", raising=False)


def _session(
    *,
    tenant_id: str = TENANT_A,
    operator_id: str = OPERATOR_A,
    operator: OperatorIdentity | None | object = _UNSET_OPERATOR,
) -> GraphSession:
    if operator is _UNSET_OPERATOR:
        identity: OperatorIdentity | None = OperatorIdentity(
            object_id=operator_id,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        )
    else:
        identity = operator  # type: ignore[assignment]
    return GraphSession(
        tenant_id,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.SIGN_IN, GraphCapability.TEAMS_CHAT_MESSAGE_SEND}),
        NOW,
        identity,
        AuthProvider.DEPLOYMENT,
    )


def test_default_disabled_without_store_or_env(auth_store) -> None:
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.authorization_source is TapSharingAuthorizationSource.NONE
    assert status.persistent_setting_enabled is None


def test_enable_and_persist(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert status.authorized_for_real_send
    assert status.authorization_source is TapSharingAuthorizationSource.PERSISTENT


def test_restart_reload_from_disk(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    reloaded = TapSharingAuthorizationStore(auth_store.path)
    status = evaluate_tap_sharing_authorization(_session(), store=reloaded)
    assert status.authorized_for_real_send


def test_disable_and_persist_blocks_sharing(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=False,
        updated_at=NOW,
    )
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.explicit_revocation


def test_different_operator_disabled(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    status = evaluate_tap_sharing_authorization(
        _session(operator_id=OPERATOR_B),
        store=auth_store,
    )
    assert not status.authorized_for_real_send


def test_different_tenant_disabled(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    status = evaluate_tap_sharing_authorization(
        _session(tenant_id=TENANT_B),
        store=auth_store,
    )
    assert not status.authorized_for_real_send


def test_malformed_configuration_fails_closed(auth_store) -> None:
    auth_store.path.parent.mkdir(parents=True, exist_ok=True)
    auth_store.path.write_text("{not json", encoding="utf-8")
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.configuration_read_failed


def test_missing_authorization_file_allows_legacy_fallback(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not auth_store.path.exists()
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert status.authorized_for_real_send
    assert status.authorization_source is TapSharingAuthorizationSource.LEGACY_ENV


def test_empty_records_file_allows_legacy_fallback(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_store.path.parent.mkdir(parents=True, exist_ok=True)
    auth_store.path.write_text(
        json.dumps({"version": 1, "records": []}),
        encoding="utf-8",
    )
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert status.authorized_for_real_send


def test_missing_records_key_fails_closed_and_blocks_legacy(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_store.path.parent.mkdir(parents=True, exist_ok=True)
    auth_store.path.write_text(json.dumps({"version": 1}), encoding="utf-8")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.configuration_read_failed


def test_null_records_fails_closed_and_blocks_legacy(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_store.path.parent.mkdir(parents=True, exist_ok=True)
    auth_store.path.write_text(
        json.dumps({"version": 1, "records": None}),
        encoding="utf-8",
    )
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.configuration_read_failed


def test_incomplete_record_fails_closed(auth_store) -> None:
    auth_store.path.parent.mkdir(parents=True, exist_ok=True)
    auth_store.path.write_text(
        json.dumps({"version": 1, "records": [{"enabled": True}]}),
        encoding="utf-8",
    )
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.configuration_read_failed


def test_legacy_env_blocked_without_valid_operator(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(
        _session(operator=None),
        store=auth_store,
    )
    assert not status.authorized_for_real_send
    with pytest.raises(TeamsTapSharingPolicyError):
        require_real_tap_teams_transmission_allowed(
            _session(operator=None),
            store=auth_store,
        )


def test_legacy_env_blocked_with_non_uuid_operator(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(
        _session(operator_id="operator"),
        store=auth_store,
    )
    assert not status.authorized_for_real_send


def test_legacy_env_still_authorizes_when_no_persistent_record(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert status.authorized_for_real_send
    assert status.authorization_source is TapSharingAuthorizationSource.LEGACY_ENV


def test_explicit_disable_overrides_legacy_env(
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT_A)
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=False,
        updated_at=NOW,
    )
    status = evaluate_tap_sharing_authorization(_session(), store=auth_store)
    assert not status.authorized_for_real_send
    assert status.explicit_revocation


def test_store_never_contains_secrets(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    raw = auth_store.path.read_text(encoding="utf-8").casefold()
    assert "tap" not in raw or "enabled" in raw
    assert "secret" not in raw
    assert "token" not in raw


def test_send_boundary_rejects_unauthorized(auth_store) -> None:
    with pytest.raises(TeamsTapSharingPolicyError):
        require_real_tap_teams_transmission_allowed(_session(), store=auth_store)


def test_send_boundary_allows_persistent_authorization(auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT_A,
        operator_object_id=OPERATOR_A,
        enabled=True,
        updated_at=NOW,
    )
    require_real_tap_teams_transmission_allowed(_session(), store=auth_store)
    assert real_tap_teams_transmission_allowed(_session(), store=auth_store)


def test_send_tap_share_message_still_requires_policy_at_boundary() -> None:
    import inspect

    params = inspect.signature(send_tap_share_message).parameters
    assert "transmission_allowed" not in params


def test_set_enabled_mkdir_failure(auth_store, monkeypatch) -> None:
    from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStoreError

    def fail_mkdir(self, *args, **kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    with pytest.raises(TapSharingAuthorizationStoreError, match="Could not save"):
        auth_store.set_enabled(
            tenant_id=TENANT_A,
            operator_object_id=OPERATOR_A,
            enabled=True,
            updated_at=NOW,
        )
    assert not auth_store.path.exists()


def test_set_enabled_write_failure(auth_store, monkeypatch) -> None:
    from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStoreError

    original_write = Path.write_text

    def fail_tmp_write(self, data, *args, **kwargs):
        if str(self).endswith(".tmp"):
            raise OSError("disk full")
        return original_write(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_tmp_write)
    with pytest.raises(TapSharingAuthorizationStoreError, match="Could not save"):
        auth_store.set_enabled(
            tenant_id=TENANT_A,
            operator_object_id=OPERATOR_A,
            enabled=True,
            updated_at=NOW,
        )
    assert not auth_store.path.exists()


def test_set_enabled_replace_failure(auth_store, monkeypatch) -> None:
    from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStoreError

    original_replace = Path.replace

    def fail_tmp_replace(self, target):
        if str(self).endswith(".tmp"):
            raise OSError("replace failed")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_tmp_replace)
    with pytest.raises(TapSharingAuthorizationStoreError, match="Could not save"):
        auth_store.set_enabled(
            tenant_id=TENANT_A,
            operator_object_id=OPERATOR_A,
            enabled=True,
            updated_at=NOW,
        )
    assert not auth_store.path.exists()
    temporary = auth_store.path.with_suffix(f"{auth_store.path.suffix}.tmp")
    assert not temporary.exists()
