"""Exchange offboarding operation tests (mocked worker)."""

from __future__ import annotations

from unittest.mock import MagicMock

from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.actions.operations_offboarding_exchange import (
    execute_remove_exchange_group_membership,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.session import ExchangeSessionService

_OID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TARGET = ActionTarget(
    target_type="user",
    object_id=_OID,
    display_name="User",
    user_principal_name="user@contoso.com",
    origin=ActionTargetOrigin.MANUAL_LIVE,
)


def _connected_service() -> ExchangeSessionService:
    service = MagicMock(spec=ExchangeSessionService)
    service.verify_connection_active.return_value = True
    service.ensure_connected_for_tenant.return_value = True
    worker = MagicMock()
    service.worker_client.return_value = worker
    return service


def test_member_absent_no_change() -> None:
    service = _connected_service()
    worker = service.worker_client()

    def request(operation, arguments=None, **kwargs):
        if operation == "get_distribution_group":
            return MagicMock(
                ok=True,
                result={
                    "identity": "dl@x.com",
                    "display_name": "DL",
                    "primary_smtp_address": "dl@x.com",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                    "is_dynamic": False,
                    "external_directory_object_id": "g1",
                    "is_dir_synced": False,
                },
            )
        if operation == "get_distribution_group_members":
            return MagicMock(ok=True, result={"members": []})
        raise AssertionError(operation)

    worker.request = request
    result = execute_remove_exchange_group_membership(
        TARGET,
        service,
        frozen_graph_group_id="g1",
        group_display_name="DL",
        exchange_identity="dl@x.com",
        primary_smtp=None,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        frozen_tenant_id="tenant",
        user_object_id=_OID,
        user_upn=TARGET.user_principal_name,
    )
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_identity_mismatch_blocked() -> None:
    service = _connected_service()
    worker = service.worker_client()

    def request(op, *args, **kwargs):
        if op == "get_distribution_group":
            return MagicMock(
                ok=True,
                result={
                    "identity": "dl@x.com",
                    "display_name": "DL",
                    "recipient_type_details": "MailUniversalDistributionGroup",
                    "is_dynamic": False,
                    "external_directory_object_id": "other-id",
                    "is_dir_synced": False,
                },
            )
        raise AssertionError(op)

    worker.request = request
    result = execute_remove_exchange_group_membership(
        TARGET,
        service,
        frozen_graph_group_id="g1",
        group_display_name="DL",
        exchange_identity="dl@x.com",
        primary_smtp=None,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        frozen_tenant_id="tenant",
        user_object_id=_OID,
        user_upn=TARGET.user_principal_name,
    )
    assert result.outcome is TargetOutcome.BLOCKED
