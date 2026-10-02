"""Exchange Online read-only discovery helpers."""

from __future__ import annotations

from mono365.exchange.errors import ExchangeError
from mono365.exchange.models import (
    ExchangeEnvironmentProbe,
    ExchangeGroupMemberSnapshot,
    ExchangeGroupSnapshot,
)
from mono365.exchange.worker import ExchangeWorkerClient


def probe_environment(worker: ExchangeWorkerClient) -> ExchangeEnvironmentProbe:
    response = worker.request("probe_environment", timeout_s=30.0)
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Exchange environment probe failed.",
            code=response.error_code or "probe_failed",
        )
    result = response.result
    return ExchangeEnvironmentProbe(
        powershell_available=bool(result.get("powershell_available")),
        module_installed=bool(result.get("module_installed")),
        module_version=(
            str(result.get("module_version"))
            if result.get("module_version")
            else None
        ),
        powershell_path=(
            str(result.get("powershell_path"))
            if result.get("powershell_path")
            else None
        ),
    )


def fetch_distribution_group(
    worker: ExchangeWorkerClient,
    identity: str,
) -> ExchangeGroupSnapshot:
    response = worker.request(
        "get_distribution_group",
        {"identity": identity},
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Distribution group could not be resolved.",
            code=response.error_code or "group_lookup_failed",
            ambiguity=response.ambiguity,
        )
    result = response.result
    return ExchangeGroupSnapshot(
        identity=str(result.get("identity") or identity),
        display_name=str(result.get("display_name") or identity),
        primary_smtp_address=(
            str(result.get("primary_smtp_address"))
            if result.get("primary_smtp_address")
            else None
        ),
        recipient_type_details=(
            str(result.get("recipient_type_details"))
            if result.get("recipient_type_details")
            else None
        ),
        is_dynamic=bool(result.get("is_dynamic")),
        external_directory_object_id=(
            str(result.get("external_directory_object_id"))
            if result.get("external_directory_object_id")
            else None
        ),
        is_dir_synced=bool(result.get("is_dir_synced")),
        alias=(
            str(result.get("alias")) if result.get("alias") else None
        ),
    )


def fetch_distribution_group_members(
    worker: ExchangeWorkerClient,
    identity: str,
) -> tuple[ExchangeGroupMemberSnapshot, ...]:
    response = worker.request(
        "get_distribution_group_members",
        {"identity": identity},
    )
    if not response.ok or response.result is None:
        raise ExchangeError(
            response.error_message or "Group membership could not be read.",
            code=response.error_code or "membership_read_failed",
            ambiguity=response.ambiguity,
        )
    members = response.result.get("members")
    if not isinstance(members, list):
        return ()
    snapshots: list[ExchangeGroupMemberSnapshot] = []
    for row in members:
        if not isinstance(row, dict):
            continue
        snapshots.append(
            ExchangeGroupMemberSnapshot(
                external_directory_object_id=(
                    str(row.get("external_directory_object_id"))
                    if row.get("external_directory_object_id")
                    else None
                ),
                primary_smtp_address=(
                    str(row.get("primary_smtp_address"))
                    if row.get("primary_smtp_address")
                    else None
                ),
                display_name=(
                    str(row.get("display_name")) if row.get("display_name") else None
                ),
            )
        )
    return tuple(snapshots)


def member_list_contains_user(
    members: tuple[ExchangeGroupMemberSnapshot, ...],
    *,
    user_object_id: str,
    user_mail: str | None,
) -> bool:
    oid_key = user_object_id.casefold()
    mail_key = user_mail.casefold() if user_mail else None
    for member in members:
        if member.external_directory_object_id and (
            member.external_directory_object_id.casefold() == oid_key
        ):
            return True
        if mail_key and member.primary_smtp_address and (
            member.primary_smtp_address.casefold() == mail_key
        ):
            return True
    return False
