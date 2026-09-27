"""Tenant ID normalization for Exchange binding."""

from __future__ import annotations


def normalize_tenant_id(value: str | None) -> str:
    if not value:
        return ""
    return value.strip().casefold().replace("{", "").replace("}", "")
