"""Immutable Asset Handover ledger models."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping


SUPPLY = "SUPPLY"
RETURN = "RETURN"
DEVICE = "DEVICE"
ACCESSORY = "ACCESSORY"
MANUAL = "MANUAL"
DOCUMENT_PENDING = "pending"
DOCUMENT_GENERATED = "generated"
DOCUMENT_FAILED = "failed"


class EventType(str, Enum):
    SUPPLY = SUPPLY
    RETURN = RETURN


class ItemKind(str, Enum):
    DEVICE = DEVICE
    ACCESSORY = ACCESSORY
    MANUAL = MANUAL


@dataclass(frozen=True, slots=True)
class EmployeeSnapshot:
    display_name: str
    upn: str | None = None
    object_id: str | None = None
    department: str | None = None
    company: str | None = None
    job_title: str | None = None
    resolved_from_graph: bool = False


@dataclass(frozen=True, slots=True)
class HandoverItem:
    item_id: str
    event_id: str
    item_kind: str
    display_name: str
    quantity: int = 1
    asset_identifier: str | None = None
    serial: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    os_name: str | None = None
    ownership: str | None = None
    assigned_upn: str | None = None
    entra_device_id: str | None = None
    intune_device_id: str | None = None
    condition_note: str | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)
    source_supply_item_id: str | None = None

    def identity_key(self) -> str:
        if self.intune_device_id:
            return f"intune:{self.intune_device_id.casefold()}"
        if self.serial:
            return f"serial:{self.serial.strip().casefold()}"
        if self.asset_identifier:
            return f"tag:{self.asset_identifier.strip().casefold()}"
        return f"name:{self.display_name.strip().casefold()}"


@dataclass(frozen=True, slots=True)
class HandoverEvent:
    event_id: str
    event_type: str
    created_at: str
    employee_display_name: str
    items: tuple[HandoverItem, ...]
    tenant_id: str | None = None
    operator_object_id: str | None = None
    operator_upn: str | None = None
    operator_display_name: str | None = None
    employee_object_id: str | None = None
    employee_upn: str | None = None
    department: str | None = None
    company: str | None = None
    job_title: str | None = None
    related_supply_event_id: str | None = None
    comments: str = ""
    generated_pdf_path: str | None = None
    document_sha256: str | None = None
    document_status: str = DOCUMENT_PENDING
    return_without_supply: bool = False
    user_signature_kind: str | None = None
    it_signature_kind: str | None = None

    @property
    def employee(self) -> EmployeeSnapshot:
        return EmployeeSnapshot(
            display_name=self.employee_display_name,
            upn=self.employee_upn,
            object_id=self.employee_object_id,
            department=self.department,
            company=self.company,
            job_title=self.job_title,
            resolved_from_graph=bool(self.employee_object_id),
        )

    def devices(self) -> tuple[HandoverItem, ...]:
        return tuple(item for item in self.items if item.item_kind == DEVICE)

    def accessories(self) -> tuple[HandoverItem, ...]:
        return tuple(item for item in self.items if item.item_kind == ACCESSORY)

    def manuals(self) -> tuple[HandoverItem, ...]:
        return tuple(item for item in self.items if item.item_kind == MANUAL)


@dataclass(frozen=True, slots=True)
class HandoverItemDraft:
    item_kind: str
    display_name: str
    quantity: int = 1
    asset_identifier: str | None = None
    serial: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    os_name: str | None = None
    ownership: str | None = None
    assigned_upn: str | None = None
    entra_device_id: str | None = None
    intune_device_id: str | None = None
    condition_note: str | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)
    source_supply_item_id: str | None = None
    source_supply_event_id: str | None = None


@dataclass(frozen=True, slots=True)
class HandoverDraft:
    event_type: str
    employee: EmployeeSnapshot
    items: tuple[HandoverItemDraft, ...]
    comments: str = ""
    tenant_id: str | None = None
    operator_object_id: str | None = None
    operator_upn: str | None = None
    operator_display_name: str | None = None
    related_supply_event_id: str | None = None
    return_without_supply: bool = False
    user_signature_kind: str | None = None
    it_signature_kind: str | None = None


@dataclass(frozen=True, slots=True)
class OutstandingAsset:
    supply_item_id: str
    supply_event_id: str
    supplied_at: str
    item_kind: str
    display_name: str
    serial: str | None
    quantity_supplied: int
    quantity_returned: int
    employee_display_name: str
    employee_upn: str | None
    employee_object_id: str | None
    manufacturer: str | None = None
    model: str | None = None
    asset_identifier: str | None = None
    intune_device_id: str | None = None

    @property
    def quantity_remaining(self) -> int:
        return max(0, self.quantity_supplied - self.quantity_returned)


class HandoverValidationError(ValueError):
    """Draft cannot be recorded."""


class AlreadyReturnedError(HandoverValidationError):
    """An item has no remaining outstanding quantity to return."""


class DocumentGenerationError(RuntimeError):
    """PDF generation failed; the ledger event was not committed."""
