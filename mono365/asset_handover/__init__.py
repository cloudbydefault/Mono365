"""Local Asset Handover custody tracker (read-only against Graph / Intune)."""

from mono365.asset_handover.catalog import PREDEFINED_ACCESSORIES
from mono365.asset_handover.models import (
    ACCESSORY,
    DEVICE,
    DOCUMENT_FAILED,
    DOCUMENT_GENERATED,
    DOCUMENT_PENDING,
    EventType,
    HandoverDraft,
    HandoverEvent,
    HandoverItem,
    ItemKind,
    MANUAL,
    OutstandingAsset,
    RETURN,
    SUPPLY,
)

__all__ = [
    "ACCESSORY",
    "DEVICE",
    "DOCUMENT_FAILED",
    "DOCUMENT_GENERATED",
    "DOCUMENT_PENDING",
    "EventType",
    "HandoverDraft",
    "HandoverEvent",
    "HandoverItem",
    "ItemKind",
    "MANUAL",
    "OutstandingAsset",
    "PREDEFINED_ACCESSORIES",
    "RETURN",
    "SUPPLY",
]
