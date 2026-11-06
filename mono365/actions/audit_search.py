"""Shared text matching for Activity UI and ActionAuditStore tail search."""

from __future__ import annotations

from dataclasses import fields


def normalize_audit_search_needle(needle: str) -> str:
    return needle.strip().casefold()


def audit_record_text_match(record: object, needle_cf: str) -> bool:
    """Case-folded substring match across all audited string fields (unified semantics)."""
    if not needle_cf:
        return True
    for field in fields(type(record)):
        val = getattr(record, field.name)
        if val is None:
            continue
        if not isinstance(val, str):
            continue
        if needle_cf in val.casefold():
            return True
    return False
