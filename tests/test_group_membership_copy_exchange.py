"""Exchange-backed group membership copy tests."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.group_membership_copy import (
    GroupMembershipCopyBackend,
    GroupMembershipCopyDirection,
    GroupMembershipCopyItem,
    GroupMembershipCopyScope,
    build_group_membership_copy_scope,
    capabilities_for_copy_scope,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.models import ExchangeGroupMemberSnapshot, ExchangeGroupSnapshot
from mono365.graph.capabilities import GraphCapability
from mono365.tools.group_compare import (
    GroupCopyEligibility,
    compare_group_memberships,
    membership_set_from_live,
)
from mono365.graph.models import LiveUser

TENANT = "11111111-1111-4111-8111-111111111111"
USER1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP_DG = "33333333-3333-4333-8333-333333333303"


def _live(user_id: str, name: str) -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _distribution_group(group_id: str, name: str, mail: str):
    return classify_group(
        {
            "id": group_id,
            "displayName": name,
            "groupTypes": [],
            "securityEnabled": False,
            "mailEnabled": True,
            "onPremisesSyncEnabled": False,
            "mail": mail,
        }
    )


def _scope_graph_only() -> GroupMembershipCopyScope:
    return GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id=GROUP_DG,
                display_name="G",
                status_label="Microsoft 365",
                copy_eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                backend=GroupMembershipCopyBackend.GRAPH,
            ),
        ),
    )


def _scope_exchange_only() -> GroupMembershipCopyScope:
    return GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER2_TO_USER1,
        source_object_id=USER2,
        source_display_name="B",
        source_user_principal_name="b@c.com",
        target_object_id=USER1,
        target_display_name="A",
        target_user_principal_name="a@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id=GROUP_DG,
                display_name="Northwind",
                status_label="Distribution",
                copy_eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
                backend=GroupMembershipCopyBackend.EXCHANGE,
                exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
                exchange_primary_smtp="northwind@contoso.com",
            ),
        ),
    )


def test_capabilities_graph_only_requires_write() -> None:
    caps = capabilities_for_copy_scope(_scope_graph_only())
    assert GraphCapability.GROUP_MEMBERS_READWRITE in caps
    assert GraphCapability.USERS_READ in caps


def test_capabilities_exchange_only_no_graph_write() -> None:
    caps = capabilities_for_copy_scope(_scope_exchange_only())
    assert GraphCapability.GROUP_MEMBERS_READWRITE not in caps
    assert GraphCapability.GROUPS_READ in caps


def test_capabilities_mixed_requires_graph_write() -> None:
    mixed = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(_scope_graph_only().groups[0], _scope_exchange_only().groups[0]),
    )
    caps = capabilities_for_copy_scope(mixed)
    assert GraphCapability.GROUP_MEMBERS_READWRITE in caps
    assert GraphCapability.GROUP_MEMBERS_READ in caps


def test_build_exchange_scope_from_comparison() -> None:
    dg = _distribution_group(GROUP_DG, "Northwind", "northwind@contoso.com")
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (dg,),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER2_TO_USER1,
        selected_group_ids=frozenset({GROUP_DG}),
    )
    assert scope.source_object_id == USER2
    assert scope.target_object_id == USER1
    assert scope.groups[0].backend is GroupMembershipCopyBackend.EXCHANGE


def test_exchange_disconnected_blocks_entire_mixed_scope() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    scope = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id="11111111-1111-4111-8111-111111111101",
                display_name="GraphG",
                status_label="Security",
                copy_eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                backend=GroupMembershipCopyBackend.GRAPH,
            ),
            GroupMembershipCopyItem(
                group_id=GROUP_DG,
                display_name="DG",
                status_label="Distribution",
                copy_eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
                backend=GroupMembershipCopyBackend.EXCHANGE,
                exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
                exchange_primary_smtp="dg@contoso.com",
            ),
        ),
    )
    target = ActionTarget(
        target_type="user",
        object_id=USER2,
        display_name="B",
        user_principal_name="b@c.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )
    mutation = MagicMock()
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = False
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    results = execute_copy_group_memberships(
        target,
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
        exchange=exchange,
    )
    assert len(results) == 2
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_exchange_add_verified_success() -> None:
    from mono365.actions.operations_group_copy_exchange import execute_add_exchange_group_membership

    item = _scope_exchange_only().groups[0]
    target = ActionTarget(
        target_type="user",
        object_id=USER1,
        display_name="A",
        user_principal_name="a@c.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    worker = MagicMock()
    exchange.worker_client.return_value = worker
    snapshot = ExchangeGroupSnapshot(
        identity="northwind@contoso.com",
        display_name="Northwind",
        primary_smtp_address="northwind@contoso.com",
        recipient_type_details="MailUniversalDistributionGroup",
        is_dynamic=False,
        external_directory_object_id=GROUP_DG,
        is_dir_synced=False,
    )
    with patch(
        "mono365.actions.operations_group_copy_exchange.fetch_distribution_group",
        return_value=snapshot,
    ), patch(
        "mono365.actions.operations_group_copy_exchange.fetch_distribution_group_members",
        side_effect=[
            (
                ExchangeGroupMemberSnapshot(
                    external_directory_object_id=USER2,
                    primary_smtp_address=None,
                    display_name=None,
                ),
            ),
            (
                ExchangeGroupMemberSnapshot(
                    external_directory_object_id=USER1,
                    primary_smtp_address=None,
                    display_name=None,
                ),
            ),
        ],
    ), patch(
        "mono365.actions.operations_group_copy_exchange.add_distribution_group_member",
    ), patch(
        "mono365.actions.operations_group_copy_exchange.poll_until",
        return_value=True,
    ):
        result = execute_add_exchange_group_membership(
            target,
            item,
            exchange,
            frozen_tenant_id=TENANT,
            source_object_id=USER2,
            source_upn="b@c.com",
            target_upn="a@c.com",
        )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_worker_ps1_lists_add_distribution_group_member() -> None:
    from pathlib import Path

    text = Path("mono365/exchange/worker.ps1").read_text(encoding="utf-8")
    assert "add_distribution_group_member" in text
    assert "Add-DistributionGroupMember" in text
    assert "Invoke-Expression" not in text


# --- Exchange add execution helpers (deterministic TOCTOU / verification) ---

_OPS = "mono365.actions.operations_group_copy_exchange"
_EXEC = "mono365.actions.group_membership_copy_execution"
GRAPH_GROUP = "11111111-1111-4111-8111-111111111101"


def _exchange_target(
    *,
    object_id: str = USER1,
    upn: str = "a@c.com",
    display_name: str = "A",
) -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=object_id,
        display_name=display_name,
        user_principal_name=upn,
        origin=ActionTargetOrigin.TOOL_LIVE,
    )


def _exchange_item(
    *,
    kind: ExchangeGroupKind = ExchangeGroupKind.DISTRIBUTION,
    smtp: str = "northwind@contoso.com",
) -> GroupMembershipCopyItem:
    return GroupMembershipCopyItem(
        group_id=GROUP_DG,
        display_name="Northwind",
        status_label="Distribution",
        copy_eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
        backend=GroupMembershipCopyBackend.EXCHANGE,
        exchange_group_kind=kind,
        exchange_primary_smtp=smtp,
    )


def _member(
    object_id: str,
    *,
    smtp: str | None = None,
) -> ExchangeGroupMemberSnapshot:
    return ExchangeGroupMemberSnapshot(
        external_directory_object_id=object_id,
        primary_smtp_address=smtp,
        display_name=None,
    )


def _dg_snapshot(**overrides: object) -> ExchangeGroupSnapshot:
    base = {
        "identity": "northwind@contoso.com",
        "display_name": "Northwind",
        "primary_smtp_address": "northwind@contoso.com",
        "recipient_type_details": "MailUniversalDistributionGroup",
        "is_dynamic": False,
        "external_directory_object_id": GROUP_DG,
        "is_dir_synced": False,
    }
    base.update(overrides)
    return ExchangeGroupSnapshot(**base)


def _mail_sec_snapshot() -> ExchangeGroupSnapshot:
    return _dg_snapshot(
        identity="sec@contoso.com",
        primary_smtp_address="sec@contoso.com",
        recipient_type_details="MailUniversalSecurityGroup",
    )


def _run_exchange_add(**kwargs):
    from contextlib import ExitStack

    from mono365.actions.operations_group_copy_exchange import (
        execute_add_exchange_group_membership,
    )

    item = kwargs.pop("item", None) or _exchange_item()
    snapshot = kwargs.pop("snapshot", None) or _dg_snapshot()
    source_object_id = kwargs.pop("source_object_id", USER2)
    members_before = kwargs.pop("members_before", (_member(source_object_id),))
    members_after = kwargs.pop("members_after", None)
    members_side_effect = kwargs.pop("members_side_effect", None)
    poll_return = kwargs.pop("poll_return", True)
    poll_invoke = kwargs.pop("poll_invoke_predicate", True)
    fetch_group_error = kwargs.pop("fetch_group_error", None)
    add_side_effect = kwargs.pop("add_side_effect", None)
    target_upn = kwargs.pop("target_upn", "a@c.com")
    connection_active = kwargs.pop("connection_active", True)
    tenant_ok = kwargs.pop("tenant_ok", True)

    exchange = MagicMock()
    exchange.verify_connection_active.return_value = connection_active
    exchange.ensure_connected_for_tenant.return_value = tenant_ok
    exchange.worker_client.return_value = MagicMock()

    target = ActionTarget(
        target_type="user",
        object_id=USER1,
        display_name="Target Display",
        user_principal_name="stale@contoso.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )

    with ExitStack() as stack:
        if fetch_group_error is not None:
            stack.enter_context(
                patch(f"{_OPS}.fetch_distribution_group", side_effect=fetch_group_error)
            )
        else:
            stack.enter_context(
                patch(f"{_OPS}.fetch_distribution_group", return_value=snapshot)
            )
        if members_side_effect is not None:
            stack.enter_context(
                patch(
                    f"{_OPS}.fetch_distribution_group_members",
                    side_effect=members_side_effect,
                )
            )
        else:
            calls: list = [members_before]
            if members_after is not None:
                calls.append(members_after)
            stack.enter_context(
                patch(
                    f"{_OPS}.fetch_distribution_group_members",
                    side_effect=calls,
                )
            )
        add_mock = stack.enter_context(patch(f"{_OPS}.add_distribution_group_member"))
        if add_side_effect is not None:
            add_mock.side_effect = add_side_effect
        if poll_return is not None:

            def _poll(pred, **kwargs):
                if poll_invoke:
                    pred()
                return poll_return

            stack.enter_context(patch(f"{_OPS}.poll_until", side_effect=_poll))

        result = execute_add_exchange_group_membership(
            target,
            item,
            exchange,
            frozen_tenant_id=TENANT,
            source_object_id=source_object_id,
            source_upn="b@c.com",
            target_upn=target_upn,
        )
    return result, add_mock


def _classified_read_for_execution(*groups):
    from mono365.graph.group_membership_read import DirectGroupMembershipReadResult

    return DirectGroupMembershipReadResult(tuple(groups), True, True)


def _membership_ids(*group_ids: str):
    from mono365.graph.group_membership_read import DirectGroupMembershipIdsResult

    return DirectGroupMembershipIdsResult(frozenset(group_ids), True)


def _static_graph_group(group_id: str, name: str):
    return classify_group(
        {
            "id": group_id,
            "displayName": name,
            "groupTypes": [],
            "securityEnabled": True,
            "mailEnabled": False,
            "onPremisesSyncEnabled": False,
        }
    )


# === TOCTOU / validation (execute_add_exchange_group_membership) ===


def test_exchange_identity_mismatch_blocks_no_add() -> None:
    snapshot = _dg_snapshot(external_directory_object_id="wrong-id")
    result, add_mock = _run_exchange_add(snapshot=snapshot)
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_recipient_kind_mismatch_blocks_no_add() -> None:
    item = _exchange_item(kind=ExchangeGroupKind.DISTRIBUTION)
    snapshot = _dg_snapshot(recipient_type_details="MailUniversalSecurityGroup")
    result, add_mock = _run_exchange_add(item=item, snapshot=snapshot)
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_frozen_mail_security_recipient_distribution_blocks() -> None:
    item = _exchange_item(
        kind=ExchangeGroupKind.MAIL_ENABLED_SECURITY,
        smtp="sec@contoso.com",
    )
    snapshot_dist = _dg_snapshot(recipient_type_details="MailUniversalDistributionGroup")
    result, add_mock = _run_exchange_add(item=item, snapshot=snapshot_dist)
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_dir_synced_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(snapshot=_dg_snapshot(is_dir_synced=True))
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_dynamic_flag_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(snapshot=_dg_snapshot(is_dynamic=True))
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_dynamic_recipient_type_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(
        snapshot=_dg_snapshot(
            is_dynamic=False,
            recipient_type_details="DynamicDistributionGroup",
        )
    )
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_source_not_member_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(members_before=(_member("other-user"),))
    assert result.outcome is TargetOutcome.BLOCKED
    assert "no longer a direct member" in (result.safe_error or "").casefold()
    add_mock.assert_not_called()


def test_exchange_target_already_member_no_change() -> None:
    result, add_mock = _run_exchange_add(
        members_before=(_member(USER2), _member(USER1)),
    )
    assert result.outcome is TargetOutcome.NO_CHANGE
    add_mock.assert_not_called()


def test_exchange_pre_mutation_membership_read_failure_blocks() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        members_side_effect=[ExchangeError("read failed", ambiguity=False)],
    )
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_group_lookup_failure_blocks() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        fetch_group_error=ExchangeError("not found", ambiguity=False),
    )
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_verify_success_one_add_call() -> None:
    result, add_mock = _run_exchange_add(
        members_after=(_member(USER2), _member(USER1)),
        poll_return=True,
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    add_mock.assert_called_once()


def test_exchange_verify_failed_target_absent() -> None:
    result, add_mock = _run_exchange_add(
        members_after=(_member(USER2),),
        poll_return=False,
        poll_invoke=True,
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFICATION_FAILED
    add_mock.assert_called_once()


def test_exchange_verify_read_failure_uncertain() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        members_side_effect=[
            (_member(USER2),),
            ExchangeError("read failed", ambiguity=False),
        ],
        poll_return=False,
        poll_invoke=True,
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert result.verification is VerificationState.UNCERTAIN
    add_mock.assert_called_once()


def test_exchange_ambiguous_mutation_target_present_verified() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        add_side_effect=ExchangeError("timeout", ambiguity=True),
        members_side_effect=[
            (_member(USER2),),
            (_member(USER2), _member(USER1)),
        ],
        poll_return=None,
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    add_mock.assert_called_once()


def test_exchange_ambiguous_mutation_target_absent_uncertain() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        add_side_effect=ExchangeError("timeout", ambiguity=True),
        members_side_effect=[
            (_member(USER2),),
            (_member(USER2),),
        ],
        poll_return=None,
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    add_mock.assert_called_once()


def test_exchange_ambiguous_mutation_verify_read_failure_uncertain() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        add_side_effect=ExchangeError("timeout", ambiguity=True),
        members_side_effect=[
            (_member(USER2),),
            ExchangeError("read failed", ambiguity=False),
        ],
        poll_return=None,
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    add_mock.assert_called_once()


def test_exchange_permission_error_failed() -> None:
    from mono365.exchange.errors import ExchangePermissionError

    result, add_mock = _run_exchange_add(
        add_side_effect=ExchangePermissionError("denied", code="permission_denied"),
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.verification is VerificationState.NOT_APPLICABLE
    assert "Bearer" not in (result.safe_error or "")
    add_mock.assert_called_once()


def test_exchange_deterministic_error_failed() -> None:
    from mono365.exchange.errors import ExchangeError

    result, add_mock = _run_exchange_add(
        add_side_effect=ExchangeError("failed", ambiguity=False),
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.verification is VerificationState.NOT_APPLICABLE
    add_mock.assert_called_once()


def test_exchange_target_upn_missing_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(target_upn=None)
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_add_uses_current_target_upn_not_display_name() -> None:
    canonical = "canonical-gid@contoso.com"
    snapshot = _dg_snapshot(identity=canonical)
    current_upn = "current.target@contoso.com"
    _, add_mock = _run_exchange_add(
        snapshot=snapshot,
        target_upn=current_upn,
        members_after=(_member(USER2), _member(USER1)),
    )
    add_mock.assert_called_once()
    assert add_mock.call_args.kwargs["group_identity"] == canonical
    assert add_mock.call_args.kwargs["member_identity"] == current_upn


def test_exchange_connection_inactive_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(connection_active=False)
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_exchange_tenant_mismatch_blocks_no_add() -> None:
    result, add_mock = _run_exchange_add(tenant_ok=False)
    assert result.outcome is TargetOutcome.BLOCKED
    add_mock.assert_not_called()


def test_mail_enabled_security_group_verified_success() -> None:
    item = _exchange_item(
        kind=ExchangeGroupKind.MAIL_ENABLED_SECURITY,
        smtp="sec@contoso.com",
    )
    snapshot = _mail_sec_snapshot()
    result, add_mock = _run_exchange_add(
        item=item,
        snapshot=snapshot,
        members_after=(_member(USER2), _member(USER1)),
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    add_mock.assert_called_once()


# === Execution layer: backend isolation & classification ===


def test_graph_only_execution_never_calls_exchange_add() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

    scope = _scope_graph_only()
    graph_g = _static_graph_group(GROUP_DG, "G")
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r",
        payload=None,
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[_classified_read_for_execution(graph_g), _classified_read_for_execution()],
    ), patch(f"{_EXEC}.read_classified_group_metadata", return_value=graph_g), patch(
        f"{_EXEC}.read_direct_group_membership_ids",
        side_effect=[
            _membership_ids(GROUP_DG),
            _membership_ids(),
            _membership_ids(GROUP_DG),
        ],
    ), patch(f"{_OPS}.add_distribution_group_member") as ex_add:
        execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER2,
                display_name="B",
                user_principal_name="b@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    ex_add.assert_not_called()


def test_exchange_only_execution_never_calls_graph_post() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient

    scope = _scope_exchange_only()
    dg = _distribution_group(GROUP_DG, "NW", "northwind@contoso.com")
    mutation = MagicMock(spec=GraphMutationClient)
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    ok = ActionTargetResult(
        target=_exchange_target(),
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        requested_change="x",
    )
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[_classified_read_for_execution(dg), _classified_read_for_execution()],
    ), patch(f"{_EXEC}.read_classified_group_metadata", return_value=dg), patch(
        f"{_EXEC}.execute_add_exchange_group_membership",
        return_value=ok,
    ) as ex_add:
        execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER1,
                display_name="A",
                user_principal_name="a@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            exchange=exchange,
        )
    mutation.add_group_member_reference.assert_not_called()
    ex_add.assert_called_once()


def test_mixed_scope_each_backend_invoked_once() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

    scope = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id=GRAPH_GROUP,
                display_name="GraphG",
                status_label="Microsoft 365",
                copy_eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                backend=GroupMembershipCopyBackend.GRAPH,
            ),
            _scope_exchange_only().groups[0],
        ),
    )
    graph_g = _static_graph_group(GRAPH_GROUP, "GraphG")
    dg = _distribution_group(GROUP_DG, "NW", "northwind@contoso.com")

    def meta(_c, gid):
        if gid.casefold() == GRAPH_GROUP.casefold():
            return graph_g
        return dg

    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r",
        payload=None,
    )
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    ex_ok = ActionTargetResult(
        target=_exchange_target(object_id=USER2, upn="b@c.com"),
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        requested_change="ex",
    )
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[
            _classified_read_for_execution(graph_g, dg),
            _classified_read_for_execution(),
        ],
    ), patch(f"{_EXEC}.read_classified_group_metadata", side_effect=meta), patch(
        f"{_EXEC}.read_direct_group_membership_ids",
        side_effect=[
            _membership_ids(GRAPH_GROUP),
            _membership_ids(),
            _membership_ids(GRAPH_GROUP),
        ],
    ), patch(
        f"{_EXEC}.execute_add_exchange_group_membership",
        return_value=ex_ok,
    ) as ex_add:
        results = execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER2,
                display_name="B",
                user_principal_name="b@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            exchange=exchange,
        )
    assert len(results) == 2
    mutation.add_group_member_reference.assert_called_once_with(GRAPH_GROUP, USER2)
    ex_add.assert_called_once()


def test_frozen_exchange_becomes_graph_copyable_blocked() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient

    scope = _scope_exchange_only()
    graph_g = _static_graph_group(GROUP_DG, "WasExchange")
    mutation = MagicMock(spec=GraphMutationClient)
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[_classified_read_for_execution(graph_g), _classified_read_for_execution()],
    ), patch(f"{_EXEC}.read_classified_group_metadata", return_value=graph_g), patch(
        f"{_OPS}.add_distribution_group_member"
    ) as ex_add:
        results = execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER1,
                display_name="A",
                user_principal_name="a@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            exchange=exchange,
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()
    ex_add.assert_not_called()


def test_frozen_exchange_becomes_privileged_blocked() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient

    scope = _scope_exchange_only()
    role = classify_group(
        {
            "id": GROUP_DG,
            "displayName": "Role",
            "isAssignableToRole": True,
            "mailEnabled": True,
        }
    )
    mutation = MagicMock(spec=GraphMutationClient)
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[_classified_read_for_execution(role), _classified_read_for_execution()],
    ), patch(f"{_EXEC}.read_classified_group_metadata", return_value=role), patch(
        f"{_OPS}.add_distribution_group_member"
    ) as ex_add:
        results = execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER1,
                display_name="A",
                user_principal_name="a@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            exchange=exchange,
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    ex_add.assert_not_called()


def test_frozen_exchange_becomes_protected_blocked() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient

    scope = _scope_exchange_only()
    synced = classify_group(
        {
            "id": GROUP_DG,
            "displayName": "Synced",
            "groupTypes": [],
            "securityEnabled": True,
            "mailEnabled": False,
            "onPremisesSyncEnabled": True,
        }
    )
    mutation = MagicMock(spec=GraphMutationClient)
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[_classified_read_for_execution(synced), _classified_read_for_execution()],
    ), patch(f"{_EXEC}.read_classified_group_metadata", return_value=synced), patch(
        f"{_OPS}.add_distribution_group_member"
    ) as ex_add:
        results = execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER1,
                display_name="A",
                user_principal_name="a@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            exchange=exchange,
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    ex_add.assert_not_called()


def test_frozen_graph_becomes_exchange_managed_blocked() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships
    from mono365.graph.mutation import GraphMutationClient

    scope = _scope_graph_only()
    dg = _distribution_group(GROUP_DG, "DG", "dg@contoso.com")
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    with patch(
        f"{_EXEC}.read_direct_group_memberships",
        side_effect=[_classified_read_for_execution(dg), _classified_read_for_execution()],
    ), patch(f"{_EXEC}.read_classified_group_metadata", return_value=dg), patch(
        f"{_OPS}.add_distribution_group_member"
    ) as ex_add:
        results = execute_copy_group_memberships(
            ActionTarget(
                target_type="user",
                object_id=USER2,
                display_name="B",
                user_principal_name="b@c.com",
                origin=ActionTargetOrigin.TOOL_LIVE,
            ),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()
    ex_add.assert_not_called()
