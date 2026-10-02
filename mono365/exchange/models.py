"""Typed Exchange Online session and IPC models (non-secret)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ExchangeSessionStatus(str, Enum):
    DISCONNECTED = "disconnected"
    STARTING = "starting"
    AUTHENTICATING = "authenticating"
    CONNECTED = "connected"
    WRONG_TENANT = "wrong_tenant"
    MODULE_MISSING = "module_missing"
    POWERSHELL_MISSING = "powershell_missing"
    MODULE_UNSUPPORTED = "module_unsupported"
    BROKEN = "broken"


@dataclass(frozen=True, slots=True)
class ExchangeConnectionInfo:
    tenant_id: str
    user_principal_name: str
    connection_id: str
    state: str
    token_expiry_utc: str | None
    module_version: str | None


@dataclass(frozen=True, slots=True)
class ExchangeEnvironmentProbe:
    powershell_available: bool
    module_installed: bool
    module_version: str | None
    powershell_path: str | None


@dataclass(frozen=True, slots=True)
class ExchangeGroupMemberSnapshot:
    external_directory_object_id: str | None
    primary_smtp_address: str | None
    display_name: str | None


@dataclass(frozen=True, slots=True)
class ExchangeGroupSnapshot:
    identity: str
    display_name: str
    primary_smtp_address: str | None
    recipient_type_details: str | None
    is_dynamic: bool
    external_directory_object_id: str | None = None
    is_dir_synced: bool = False
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class ExchangeDistributionGroupSearchResult:
    exchange_identity: str
    display_name: str
    alias: str | None
    primary_smtp_address: str | None
    external_directory_object_id: str | None
    recipient_type_details: str
    is_dir_synced: bool = False
    is_dynamic: bool = False


@dataclass(frozen=True, slots=True)
class ExchangeSharedMailboxSnapshot:
    exchange_identity: str
    display_name: str
    primary_smtp_address: str | None
    external_directory_object_id: str | None
    recipient_type_details: str | None


@dataclass(frozen=True, slots=True)
class ExchangeDelegateSearchResult:
    exchange_identity: str
    display_name: str
    primary_smtp_address: str | None
    user_principal_name: str | None
    external_directory_object_id: str | None
    recipient_type_details: str
    account_enabled: bool | None = None
    user_type: str | None = None


@dataclass(frozen=True, slots=True)
class ExchangeRecipientSnapshot:
    identity: str
    display_name: str
    primary_smtp_address: str | None
    external_directory_object_id: str | None
    recipient_type_details: str | None


@dataclass(frozen=True, slots=True)
class ExchangeDelegatePermissionIdentity:
    identity: str
    display_name: str | None = None
    primary_smtp_address: str | None = None
    external_directory_object_id: str | None = None


@dataclass(frozen=True, slots=True)
class ExchangeWorkerResponse:
    request_id: str
    ok: bool
    result: dict[str, object] | None = None
    error_code: str | None = None
    error_message: str | None = None
    ambiguity: bool = False
