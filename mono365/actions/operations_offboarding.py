"""Offboarding access-cleanup mutations with verification."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_licenses import read_direct_license_skus
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient

_GROUP_PERMISSION_MESSAGE = (
    "Group membership could not be removed. The delegated permission or "
    "signed-in administrator role may not permit this group change."
)
_LICENSE_PERMISSION_MESSAGE = (
    "Direct licenses could not be removed. The delegated permission or "
    "signed-in administrator role may not permit license assignment changes."
)
_UNCERTAIN_MESSAGE = (
    "Microsoft Graph did not return a definitive result. Verify the target "
    "before retrying."
)
_MEMBERSHIP_UNVERIFIED = (
    "Current group membership could not be verified before removal."
)


def execute_remove_group_membership(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    group_id: str,
    group_display_name: str,
) -> ActionTargetResult:
    assert target.object_id is not None
    path = (
        f"/groups/{quote(group_id, safe='')}/members/"
        f"{quote(target.object_id, safe='')}/$ref"
    )
    label = f"Remove group: {group_display_name}"
    membership = _is_member(client, target.object_id, group_id)
    if membership is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
            pre_state="Member",
        )
    if membership is None:
        return _uncertain(target, None, label, _MEMBERSHIP_UNVERIFIED)
    try:
        result = mutation.delete_reference(
            path,
            capability=GraphCapability.GROUP_MEMBERS_READWRITE,
        )
    except GraphPermissionError as error:
        return _failed(target, _GROUP_PERMISSION_MESSAGE, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_membership_after_ambiguity(
            target,
            client,
            group_id,
            error.details.request_id,
            label,
            error.details.message,
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if result.status == 204 or result.success:
        return _verify_membership_removed(target, client, group_id, result.request_id, label)
    return _failed(target, "Group membership removal failed.", result.request_id, label)


def execute_remove_direct_licenses(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    sku_ids: tuple[str, ...],
    sku_labels: tuple[str, ...],
) -> ActionTargetResult:
    assert target.object_id is not None
    label = f"Remove direct licenses: {', '.join(sku_labels)}"
    pre_read = read_direct_license_skus(client, target.object_id)
    if not pre_read.readable:
        return _uncertain(
            target,
            None,
            label,
            pre_read.safe_error or _UNCERTAIN_MESSAGE,
        )
    to_remove = [sku for sku in sku_ids if sku in pre_read.sku_ids]
    if not to_remove:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
        )
    path = f"/users/{quote(target.object_id, safe='')}/assignLicense"
    body = {"addLicenses": [], "removeLicenses": to_remove}
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.LICENSE_ASSIGNMENT_READWRITE,
            json_body=body,
        )
    except GraphPermissionError as error:
        return _failed(target, _LICENSE_PERMISSION_MESSAGE, error.details.request_id, label)
    except GraphNetworkError as error:
        return _verify_license_after_ambiguity(
            target,
            client,
            to_remove,
            error.details.request_id,
            label,
            error.details.message,
        )
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id, label)
    if not result.success:
        return _failed(target, "License removal failed.", result.request_id, label)
    return _verify_licenses_removed(target, client, to_remove, result.request_id, label)


def _is_member(client: GraphClient, user_id: str, group_id: str) -> bool | None:
    path = f"/users/{quote(user_id, safe='')}/memberOf/microsoft.graph.group?$select=id"
    try:
        rows, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.GROUP_MEMBERS_READ,
        )
    except Exception:
        return None
    if not complete:
        return None
    for row in rows:
        if row.get("id") == group_id:
            return True
    return False


def _verify_membership_removed(
    target: ActionTarget,
    client: GraphClient,
    group_id: str,
    request_id: str | None,
    label: str,
) -> ActionTargetResult:
    state = _is_member(client, target.object_id or "", group_id)
    if state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    if state is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFICATION_FAILED,
            safe_error="Group membership is still present after removal.",
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label)


def _verify_membership_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    group_id: str,
    request_id: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    state = _is_member(client, target.object_id or "", group_id)
    if state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label, message)


def _verify_licenses_removed(
    target: ActionTarget,
    client: GraphClient,
    sku_ids: list[str],
    request_id: str | None,
    label: str,
) -> ActionTargetResult:
    remaining = read_direct_license_skus(client, target.object_id or "")
    if not remaining.readable:
        return _uncertain(target, request_id, label, remaining.safe_error)
    if not any(sku in remaining.sku_ids for sku in sku_ids):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFICATION_FAILED,
        safe_error="Direct license assignments are still present.",
        request_id=request_id,
        requested_change=label,
    )


def _verify_license_after_ambiguity(
    target: ActionTarget,
    client: GraphClient,
    sku_ids: list[str],
    request_id: str | None,
    label: str,
    message: str,
) -> ActionTargetResult:
    remaining = read_direct_license_skus(client, target.object_id or "")
    if not remaining.readable:
        return _uncertain(target, request_id, label, remaining.safe_error or message)
    if not any(sku in remaining.sku_ids for sku in sku_ids):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            requested_change=label,
        )
    return _uncertain(target, request_id, label, message)


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    label: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
        requested_change=label,
    )


def _uncertain(
    target: ActionTarget,
    request_id: str | None,
    label: str,
    message: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error=message or _UNCERTAIN_MESSAGE,
        request_id=request_id,
        requested_change=label,
    )
