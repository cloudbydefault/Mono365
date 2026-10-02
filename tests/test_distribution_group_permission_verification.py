"""Distribution list permission verification and identity matching."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation_execution import _target_for_mutation
from mono365.actions.operations_distribution_group_permissions import (
    execute_distribution_group_permission_mutation,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.exchange.models import ExchangeDelegatePermissionIdentity
from mono365.exchange.shared_mailbox_permissions import (
    delegate_identity_matches,
    permission_list_contains_delegate,
)
from mono365.ui.exchange_permission_studio import _result_mark
from tests.distribution_group_delegation_fakes import DL_ID, dl_mutation, seed_distribution_groups
from tests.shared_mailbox_delegation_fakes import (
    DEL_OID,
    DEL_UPN,
    EPOCH,
    TENANT,
    FakeClock,
    FakeExchange,
    FakeWorker,
    delegate,
)


def test_send_as_verification_matches_alternate_trustee_identity() -> None:
    row = ExchangeDelegatePermissionIdentity(
        identity=f"CN=Alex Wilber,OU=Users,DC=contoso,DC=com",
        primary_smtp_address=DEL_UPN,
        external_directory_object_id=DEL_OID,
    )
    assert delegate_identity_matches(
        row,
        delegate_exchange_identity="Alex Wilber",
        delegate_object_id=DEL_OID,
        delegate_primary_smtp=DEL_UPN,
    )


def test_send_on_behalf_verification_matches_dn_delegate_row() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.send_on_behalf_delegate_rows[DL_ID.casefold()] = [
        {
            "identity": "CN=Alex Wilber,OU=Users,DC=contoso,DC=com",
            "external_directory_object_id": DEL_OID,
            "primary_smtp_address": DEL_UPN,
        }
    ]
    rows = worker.send_on_behalf_delegate_rows[DL_ID.casefold()]
    parsed = tuple(
        ExchangeDelegatePermissionIdentity(
            identity=str(row["identity"]),
            primary_smtp_address=row.get("primary_smtp_address"),
            external_directory_object_id=row.get("external_directory_object_id"),
        )
        for row in rows
    )
    person = delegate()
    assert permission_list_contains_delegate(
        parsed,
        delegate_exchange_identity=person.exchange_identity,
        delegate_object_id=person.object_id,
        delegate_primary_smtp=person.primary_smtp_address,
        delegate_user_principal_name=person.user_principal_name,
    )


def test_mutation_warning_without_state_change_not_verified_success() -> None:
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.mutation_warnings["grant_recipient_send_as"] = (
        "The operation completed with a warning.",
    )
    clock = FakeClock()
    mutation = dl_mutation(
        ExchangePermissionKind.SEND_AS, ExchangePermissionOperation.GRANT
    )
    result = execute_distribution_group_permission_mutation(
        _target_for_mutation(mutation),
        mutation,
        FakeExchange(worker),
        frozen_tenant_id=TENANT,
        frozen_exchange_epoch=EPOCH,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result.result.verification is not VerificationState.VERIFIED_SUCCESS
    assert "warning" in (result.result.safe_error or "").casefold()


def test_unverified_result_does_not_render_check_mark() -> None:
    from unittest.mock import MagicMock

    from mono365.actions.plan import ActionTargetResult

    item = ActionTargetResult(
        target=MagicMock(),
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.ACKNOWLEDGED_DELAYED,
        requested_change="Grant Send As",
    )
    assert _result_mark(item) != "✓"
    assert _result_mark(item) == "…"
