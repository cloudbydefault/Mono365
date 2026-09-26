"""Direct license assignment reads for offboarding (tri-state)."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages


@dataclass(frozen=True, slots=True)
class DirectLicenseReadResult:
    sku_ids: frozenset[str]
    complete: bool
    safe_error: str | None = None

    @property
    def readable(self) -> bool:
        return self.complete and self.safe_error is None


def read_direct_license_skus(client: GraphClient, user_id: str) -> DirectLicenseReadResult:
    path = f"/users/{quote(user_id, safe='')}/licenseAssignmentStates"
    try:
        rows, complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.USERS_READ,
        )
    except Exception as error:
        return DirectLicenseReadResult(
            frozenset(),
            complete=False,
            safe_error=str(error) or "License assignment state could not be read.",
        )
    if not complete:
        return DirectLicenseReadResult(
            frozenset(),
            complete=False,
            safe_error="License assignment discovery was incomplete.",
        )
    direct: set[str] = set()
    for row in rows:
        sku_id = row.get("skuId")
        if isinstance(sku_id, str) and sku_id and row.get("assignedByGroup") is None:
            direct.add(sku_id)
    return DirectLicenseReadResult(frozenset(direct), complete=True)
