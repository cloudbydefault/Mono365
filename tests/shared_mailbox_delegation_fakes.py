"""Fakes for shared mailbox delegation tests (no live Exchange)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from mono365.actions.shared_mailbox_delegation import (
    ExchangeDelegationResourceKind,
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegationMailbox,
    SharedMailboxDelegationMutation,
    SharedMailboxDelegationScope,
    SharedMailboxDelegationTarget,
    SharedMailboxDelegate,
    SharedMailboxPermissionChange,
)
from mono365.actions.shared_mailbox_delegation_classify import build_scope_mutations
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.models import ExchangeWorkerResponse
from mono365.graph.errors import GraphErrorDetails, GraphNotFoundError
from mono365.graph.models import LiveUser
from mono365.targets.models import TargetIdentity, TargetType

TENANT = "11111111-1111-4111-8111-111111111111"
GENERATION = 3
EPOCH = 7
MB_ID = "support"
MB_SMTP = "support@contoso.com"
MB_OID = "mb-guid"
DEL_ID = "alex@contoso.com"
DEL_OID = "user-guid"
DEL_UPN = "alex@contoso.com"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeWorker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.mutation_calls: list[tuple[str, dict]] = []
        self.recipients: dict[str, dict] = {}
        self.full_access: dict[str, list[str]] = {}
        self.send_as: dict[str, list[str]] = {}
        self.send_on_behalf: dict[str, list[str]] = {}
        self.groups: dict[str, dict] = {}
        self.group_members: dict[str, list[dict]] = {}
        self.failures: dict[str, ExchangeWorkerResponse] = {}
        self.auto_apply = False
        self.mutation_warnings: dict[str, tuple[str, ...]] = {}
        self.send_on_behalf_delegate_rows: dict[str, list[dict]] = {}
        self.verify_poll_count = 0
        self.apply_grant_on_verify_poll: int | None = None

    def request(self, operation: str, arguments=None, timeout_s=None):
        args = dict(arguments or {})
        self.calls.append((operation, args))
        if operation in {
            "grant_mailbox_full_access",
            "remove_mailbox_full_access",
            "grant_recipient_send_as",
            "remove_recipient_send_as",
            "grant_mailbox_send_on_behalf",
            "remove_mailbox_send_on_behalf",
            "grant_distribution_group_send_on_behalf",
            "remove_distribution_group_send_on_behalf",
        }:
            self.mutation_calls.append((operation, args))
        failed = self.failures.get(operation)
        if failed is not None:
            return failed
        if operation == "get_recipient":
            identity = str(args.get("identity") or "")
            row = self.recipients.get(identity.casefold())
            if row is None:
                return ExchangeWorkerResponse(
                    "r",
                    False,
                    error_code="not_found",
                    error_message="Recipient not found.",
                )
            return ExchangeWorkerResponse("r", True, result=row)
        if operation == "get_mailbox_full_access_permissions":
            return ExchangeWorkerResponse(
                "r",
                True,
                result={"delegates": _rows(self.full_access, args)},
            )
        if operation == "get_recipient_send_as_permissions":
            return ExchangeWorkerResponse(
                "r",
                True,
                result={"trustees": _rows(self.send_as, args)},
            )
        if operation == "get_mailbox_send_on_behalf_permissions":
            return ExchangeWorkerResponse(
                "r",
                True,
                result={"delegates": _rows(self.send_on_behalf, args)},
            )
        if operation == "get_distribution_group_members":
            identity = str(args.get("identity") or "").casefold()
            members = list(self.group_members.get(identity, []))
            return ExchangeWorkerResponse("r", True, result={"members": members})
        if operation == "add_distribution_group_member":
            group_identity = str(args.get("group_identity") or "").casefold()
            member_identity = str(args.get("member_identity") or "")
            if self.auto_apply:
                self._apply_add_group_member(group_identity, member_identity)
            return ExchangeWorkerResponse(
                "r",
                True,
                result={
                    "group_identity": group_identity,
                    "member_identity": member_identity,
                },
            )
        if operation == "remove_distribution_group_member":
            group_identity = str(args.get("group_identity") or "").casefold()
            member_identity = str(args.get("member_identity") or "")
            if self.auto_apply:
                self._apply_remove_group_member(group_identity, member_identity)
            return ExchangeWorkerResponse(
                "r",
                True,
                result={
                    "group_identity": group_identity,
                    "member_identity": member_identity,
                },
            )
        if operation == "get_distribution_group":
            identity = str(args.get("identity") or "")
            row = self.groups.get(identity.casefold())
            if row is None:
                return ExchangeWorkerResponse(
                    "r",
                    False,
                    error_code="not_found",
                    error_message="Distribution group not found.",
                )
            return ExchangeWorkerResponse("r", True, result=dict(row))
        if operation == "get_distribution_group_send_on_behalf_permissions":
            return ExchangeWorkerResponse(
                "r",
                True,
                result={"delegates": _rows(self.send_on_behalf, args)},
            )
        if operation == "search_distribution_groups":
            query_raw = str(args.get("query") or "").strip()
            limit = int(args.get("limit") or 25)
            matches: list[dict] = []
            if "@" in query_raw:
                key = query_raw.casefold()
                for row in self.groups.values():
                    candidates = (
                        str(row.get("identity") or ""),
                        str(row.get("primary_smtp_address") or ""),
                        str(row.get("alias") or ""),
                    )
                    if not any(value.casefold() == key for value in candidates if value):
                        continue
                    mapped = dict(row)
                    mapped["exchange_identity"] = row.get("identity")
                    matches.append(mapped)
                    break
                return ExchangeWorkerResponse("r", True, result={"groups": matches})
            query = query_raw.casefold()
            for row in self.groups.values():
                type_name = str(row.get("recipient_type_details") or "").casefold()
                if type_name not in {
                    "mailuniversaldistributiongroup",
                    "mailuniversalsecuritygroup",
                }:
                    continue
                haystack = " ".join(
                    filter(
                        None,
                        [
                            str(row.get("display_name") or ""),
                            str(row.get("primary_smtp_address") or ""),
                            str(row.get("alias") or ""),
                        ],
                    )
                ).casefold()
                if query and query not in haystack:
                    continue
                mapped = dict(row)
                mapped["exchange_identity"] = row.get("identity")
                matches.append(mapped)
                if len(matches) >= limit:
                    break
            return ExchangeWorkerResponse("r", True, result={"groups": matches})
        if operation == "list_distribution_groups":
            matches: list[dict] = []
            for row in self.groups.values():
                type_name = str(row.get("recipient_type_details") or "").casefold()
                if type_name not in {
                    "mailuniversaldistributiongroup",
                    "mailuniversalsecuritygroup",
                }:
                    continue
                mapped = dict(row)
                mapped["exchange_identity"] = row.get("identity")
                matches.append(mapped)
            return ExchangeWorkerResponse("r", True, result={"groups": matches})
        if operation == "list_shared_mailboxes":
            mailboxes = [
                dict(row)
                for row in self.recipients.values()
                if str(row.get("recipient_type_details") or "").casefold()
                == "sharedmailbox"
            ]
            for row in mailboxes:
                row["exchange_identity"] = row.get("identity")
            return ExchangeWorkerResponse("r", True, result={"mailboxes": mailboxes})
        if operation == "search_delegate_recipients":
            query_raw = str(args.get("query") or "").strip()
            limit = int(args.get("limit") or 25)
            matches: list[dict] = []
            if "@" in query_raw:
                key = query_raw.casefold()
                for row in self.recipients.values():
                    candidates = (
                        str(row.get("identity") or ""),
                        str(row.get("user_principal_name") or ""),
                        str(row.get("primary_smtp_address") or ""),
                    )
                    if not any(value.casefold() == key for value in candidates if value):
                        continue
                    if (
                        str(row.get("recipient_type_details") or "").casefold()
                        != "usermailbox"
                    ):
                        return ExchangeWorkerResponse(
                            "r", True, result={"recipients": []}
                        )
                    mapped = dict(row)
                    mapped["exchange_identity"] = row.get("identity")
                    matches.append(mapped)
                    break
                return ExchangeWorkerResponse("r", True, result={"recipients": matches})
            query = query_raw.casefold()
            for row in self.recipients.values():
                if str(row.get("recipient_type_details") or "").casefold() != "usermailbox":
                    continue
                haystack = " ".join(
                    filter(
                        None,
                        [
                            str(row.get("display_name") or ""),
                            str(row.get("primary_smtp_address") or ""),
                            str(row.get("user_principal_name") or ""),
                        ],
                    )
                ).casefold()
                if query and query not in haystack:
                    continue
                mapped = dict(row)
                mapped["exchange_identity"] = row.get("identity")
                matches.append(mapped)
                if len(matches) >= limit:
                    break
            return ExchangeWorkerResponse("r", True, result={"recipients": matches})
        if operation == "verify_recipient_send_as_permission":
            identity = str(args.get("identity") or "").casefold()
            trustee = str(args.get("trustee_identity") or "")
            self.verify_poll_count += 1
            if (
                self.apply_grant_on_verify_poll is not None
                and self.verify_poll_count >= self.apply_grant_on_verify_poll
            ):
                self._apply(
                    "grant_recipient_send_as",
                    {
                        "mailbox_identity": identity,
                        "delegate_identity": trustee,
                    },
                )
            rows = _permission_rows(self.send_as, identity)
            granted = _delegate_present(
                rows,
                trustee,
            )
            return ExchangeWorkerResponse(
                "r",
                True,
                result={
                    "granted": granted,
                    "identity": identity,
                    "trustee_identity": trustee,
                },
            )
        if operation == "verify_distribution_group_send_on_behalf_delegate":
            identity = str(args.get("identity") or "").casefold()
            rows = self.send_on_behalf_delegate_rows.get(identity)
            if rows is None:
                rows = _permission_rows(self.send_on_behalf, identity)
            return ExchangeWorkerResponse("r", True, result={"delegates": rows})
        if operation in {
            "grant_mailbox_full_access",
            "remove_mailbox_full_access",
            "grant_recipient_send_as",
            "remove_recipient_send_as",
            "grant_mailbox_send_on_behalf",
            "remove_mailbox_send_on_behalf",
            "grant_distribution_group_send_on_behalf",
            "remove_distribution_group_send_on_behalf",
        }:
            warnings = list(self.mutation_warnings.get(operation, ()))
            if self.auto_apply:
                self._apply(operation, args)
            target = (
                args.get("mailbox_identity")
                or args.get("group_identity")
                or ""
            )
            payload = {
                "warnings": warnings,
                "target_identity": target,
                "delegate_identity": args.get("delegate_identity"),
            }
            if operation.startswith("remove"):
                payload["removed"] = True
            else:
                payload["granted"] = True
            return ExchangeWorkerResponse("r", True, result=payload)
        if self.auto_apply:
            self._apply(operation, args)
        return ExchangeWorkerResponse("r", True, result={"ok": True})

    def _apply(self, operation: str, args: dict) -> None:
        mailbox = str(args.get("mailbox_identity") or "").casefold()
        delegate = str(args.get("delegate_identity") or "")
        if operation == "grant_mailbox_full_access":
            self.full_access.setdefault(mailbox, [])
            if delegate not in self.full_access[mailbox]:
                self.full_access[mailbox].append(delegate)
        elif operation == "remove_mailbox_full_access":
            current = self.full_access.get(mailbox, [])
            self.full_access[mailbox] = [item for item in current if item != delegate]
        elif operation == "grant_recipient_send_as":
            self.send_as.setdefault(mailbox, [])
            if delegate not in self.send_as[mailbox]:
                self.send_as[mailbox].append(delegate)
        elif operation == "remove_recipient_send_as":
            current = self.send_as.get(mailbox, [])
            self.send_as[mailbox] = [item for item in current if item != delegate]
        elif operation == "grant_mailbox_send_on_behalf":
            self.send_on_behalf.setdefault(mailbox, [])
            if delegate not in self.send_on_behalf[mailbox]:
                self.send_on_behalf[mailbox].append(delegate)
        elif operation == "remove_mailbox_send_on_behalf":
            current = self.send_on_behalf.get(mailbox, [])
            self.send_on_behalf[mailbox] = [
                item for item in current if item != delegate
            ]
        elif operation == "grant_distribution_group_send_on_behalf":
            group = str(args.get("group_identity") or "").casefold()
            self.send_on_behalf.setdefault(group, [])
            if delegate not in self.send_on_behalf[group]:
                self.send_on_behalf[group].append(delegate)
        elif operation == "remove_distribution_group_send_on_behalf":
            group = str(args.get("group_identity") or "").casefold()
            current = self.send_on_behalf.get(group, [])
            self.send_on_behalf[group] = [item for item in current if item != delegate]

    def _apply_add_group_member(self, group_identity: str, member_identity: str) -> None:
        row = self.recipients.get(member_identity.casefold())
        if row is None:
            for candidate in self.recipients.values():
                for key in (
                    candidate.get("identity"),
                    candidate.get("user_principal_name"),
                    candidate.get("primary_smtp_address"),
                ):
                    if key and str(key).casefold() == member_identity.casefold():
                        row = candidate
                        break
                if row is not None:
                    break
        member_row = {
            "external_directory_object_id": row.get("external_directory_object_id")
            if row
            else None,
            "primary_smtp_address": (
                row.get("primary_smtp_address") or row.get("user_principal_name")
                if row
                else member_identity
            ),
            "display_name": row.get("display_name") if row else member_identity,
        }
        members = self.group_members.setdefault(group_identity, [])
        if not any(
            member_list_entry_matches(member_row, existing) for existing in members
        ):
            members.append(member_row)

    def _apply_remove_group_member(
        self, group_identity: str, member_identity: str
    ) -> None:
        members = list(self.group_members.get(group_identity, []))
        lookup = {
            "external_directory_object_id": None,
            "primary_smtp_address": member_identity,
        }
        row = self.recipients.get(member_identity.casefold())
        if row is None:
            for candidate in self.recipients.values():
                for key in (
                    candidate.get("identity"),
                    candidate.get("user_principal_name"),
                    candidate.get("primary_smtp_address"),
                ):
                    if key and str(key).casefold() == member_identity.casefold():
                        row = candidate
                        break
                if row is not None:
                    break
        if row is not None:
            lookup = {
                "external_directory_object_id": row.get("external_directory_object_id"),
                "primary_smtp_address": row.get("primary_smtp_address")
                or row.get("user_principal_name")
                or member_identity,
            }
        self.group_members[group_identity] = [
            existing
            for existing in members
            if not member_list_entry_matches(lookup, existing)
        ]


def member_list_entry_matches(left: dict, right: dict) -> bool:
    left_oid = left.get("external_directory_object_id")
    right_oid = right.get("external_directory_object_id")
    if left_oid and right_oid and str(left_oid).casefold() == str(right_oid).casefold():
        return True
    left_mail = left.get("primary_smtp_address")
    right_mail = right.get("primary_smtp_address")
    if left_mail and right_mail and str(left_mail).casefold() == str(right_mail).casefold():
        return True
    return False


def _rows(store: dict[str, list[str]], args: dict) -> list[dict[str, str | None]]:
    identity = str(args.get("identity") or "").casefold()
    return [{"identity": item} for item in store.get(identity, [])]


def _permission_rows(store: dict[str, list[str]], identity: str) -> list[dict]:
    return [{"identity": item} for item in store.get(identity.casefold(), [])]


def _delegate_present(rows: list[dict], trustee: str) -> bool:
    from mono365.exchange.models import ExchangeDelegatePermissionIdentity
    from mono365.exchange.shared_mailbox_permissions import permission_list_contains_delegate

    parsed = tuple(
        ExchangeDelegatePermissionIdentity(
            identity=str(row.get("identity") or ""),
            display_name=row.get("display_name"),
            primary_smtp_address=row.get("primary_smtp_address"),
            external_directory_object_id=row.get("external_directory_object_id"),
        )
        for row in rows
        if row.get("identity")
    )
    return permission_list_contains_delegate(
        parsed,
        delegate_exchange_identity=trustee,
        delegate_object_id=None,
        delegate_primary_smtp=trustee if "@" in trustee else None,
    )


class FakeExchange:
    def __init__(
        self,
        worker: FakeWorker | None = None,
        *,
        connected: bool = True,
        tenant: str = TENANT,
        epoch: int = EPOCH,
    ) -> None:
        self._worker = worker or FakeWorker()
        self.connected = connected
        self.tenant = tenant
        self.lifecycle_epoch = epoch

    def worker_client(self) -> FakeWorker:
        return self._worker

    def verify_connection_active(self) -> bool:
        return self.connected

    def ensure_connected_for_tenant(self, tenant_id: str) -> bool:
        return self.connected and tenant_id.casefold() == self.tenant.casefold()


class FakeUsers:
    def __init__(self, users: dict[str, LiveUser] | None = None) -> None:
        self.users = users or {}

    def get(self, identifier: str) -> LiveUser:
        live = self.users.get(identifier)
        if live is None:
            raise GraphNotFoundError(
                GraphErrorDetails(404, "NotFound", "User not found.")
            )
        return live


def mailbox(
    *,
    identity: str = MB_ID,
    name: str = "Support",
    smtp: str = MB_SMTP,
    object_id: str = MB_OID,
) -> SharedMailboxDelegationMailbox:
    return SharedMailboxDelegationMailbox(
        exchange_identity=identity,
        display_name=name,
        primary_smtp_address=smtp,
        external_directory_object_id=object_id,
    )


def delegate(
    *,
    identity: str = DEL_ID,
    object_id: str = DEL_OID,
    name: str = "Alex Wilber",
    upn: str = DEL_UPN,
    smtp: str = DEL_UPN,
) -> SharedMailboxDelegate:
    return SharedMailboxDelegate(
        exchange_identity=identity,
        object_id=object_id,
        display_name=name,
        user_principal_name=upn,
        primary_smtp_address=smtp,
    )


def live_user(
    *,
    object_id: str = DEL_OID,
    name: str = "Alex Wilber",
    upn: str = DEL_UPN,
    mail: str = DEL_UPN,
) -> LiveUser:
    return LiveUser(
        id=object_id,
        display_name=name,
        user_principal_name=upn,
        mail=mail,
        account_enabled=True,
        user_type="Member",
    )


def recipient_row(
    *,
    identity: str = MB_ID,
    display_name: str = "Support",
    smtp: str = MB_SMTP,
    object_id: str = MB_OID,
    recipient_type: str = "SharedMailbox",
) -> dict[str, str | None]:
    return {
        "identity": identity,
        "display_name": display_name,
        "primary_smtp_address": smtp,
        "external_directory_object_id": object_id,
        "recipient_type_details": recipient_type,
    }


def seed_standard(worker: FakeWorker) -> None:
    worker.recipients[MB_ID.casefold()] = recipient_row()
    worker.recipients[MB_SMTP.casefold()] = recipient_row()
    worker.recipients[DEL_ID.casefold()] = recipient_row(
        identity=DEL_ID,
        display_name="Alex Wilber",
        smtp=DEL_UPN,
        object_id=DEL_OID,
        recipient_type="UserMailbox",
    )


def grant_changes(
    *,
    auto_mapping: bool = True,
    full=ExchangePermissionOperation.GRANT,
    send_as=ExchangePermissionOperation.GRANT,
    behalf=ExchangePermissionOperation.GRANT,
) -> tuple[
    SharedMailboxPermissionChange,
    SharedMailboxPermissionChange,
    SharedMailboxPermissionChange,
]:
    return (
        SharedMailboxPermissionChange(
            ExchangePermissionKind.FULL_ACCESS, full, auto_mapping=auto_mapping
        ),
        SharedMailboxPermissionChange(ExchangePermissionKind.SEND_AS, send_as),
        SharedMailboxPermissionChange(ExchangePermissionKind.SEND_ON_BEHALF, behalf),
    )


def pair_map(
    mailboxes: tuple[SharedMailboxDelegationMailbox, ...],
    delegates: tuple[SharedMailboxDelegate, ...],
    changes,
) -> dict[tuple[str, str], tuple]:
    mapping: dict[tuple[str, str], tuple] = {}
    for item in mailboxes:
        for person in delegates:
            mapping[
                (item.exchange_identity.casefold(), person.object_id.casefold())
            ] = changes
    return mapping


def mutation(
    permission: ExchangePermissionKind,
    operation: ExchangePermissionOperation,
    *,
    auto_mapping: bool = False,
    mb: SharedMailboxDelegationMailbox | None = None,
    person: SharedMailboxDelegate | None = None,
) -> SharedMailboxDelegationMutation:
    return SharedMailboxDelegationMutation(
        mailbox=mb or mailbox(),
        delegate=person or delegate(),
        permission=permission,
        operation=operation,
        auto_mapping=auto_mapping,
    )


def scope_from_targets(
    targets: tuple[SharedMailboxDelegationTarget, ...],
    *,
    tenant: str = TENANT,
    generation: int = GENERATION,
    epoch: int = EPOCH,
) -> SharedMailboxDelegationScope:
    return SharedMailboxDelegationScope(
        tenant_id=tenant,
        graph_generation=generation,
        exchange_epoch=epoch,
        resource_kind=ExchangeDelegationResourceKind.SHARED_MAILBOX,
        targets=targets,
        mutations=build_scope_mutations(targets),
    )


def action_target_for(item: SharedMailboxDelegationMutation) -> ActionTarget:
    from mono365.actions.shared_mailbox_delegation import target_object_id

    return ActionTarget(
        target_type="exchange_permission",
        object_id=target_object_id(
            item.mailbox.exchange_identity,
            item.delegate.object_id,
            item.permission,
        ),
        display_name=item.mailbox.display_name,
        user_principal_name=item.delegate.user_principal_name,
        origin=ActionTargetOrigin.TOOL_LIVE,
        exchange_mailbox_identity=item.mailbox.exchange_identity,
        exchange_delegate_identity=item.delegate.exchange_identity,
        exchange_delegate_display_name=item.delegate.display_name,
        exchange_permission_kind=item.permission.value,
    )


def identity_for(object_id: str = DEL_OID, upn: str = DEL_UPN) -> TargetIdentity:
    return TargetIdentity(
        target_type=TargetType.USER,
        stable_identifier=object_id,
        display_label="Alex Wilber",
        primary_identifier=upn,
        source_family="test",
        source_snapshot=Path("/"),
        captured_at=datetime.now(timezone.utc),
    )


def denied() -> ExchangeWorkerResponse:
    return ExchangeWorkerResponse(
        "r",
        False,
        error_code="operation_failed",
        error_message="AccessDenied: not authorized (403)",
    )


def ambiguous() -> ExchangeWorkerResponse:
    return ExchangeWorkerResponse(
        "r",
        False,
        error_code="timeout",
        error_message="Worker transport timed out.",
        ambiguity=True,
    )
