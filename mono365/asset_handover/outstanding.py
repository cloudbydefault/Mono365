"""Derive current outstanding custody from append-only Supply minus Return."""

from __future__ import annotations

from collections import defaultdict

from mono365.asset_handover.models import (
    OutstandingAsset,
    RETURN,
    SUPPLY,
)
from mono365.asset_handover.store import AssetHandoverStore


def outstanding_assets(
    store: AssetHandoverStore,
    *,
    employee_object_id: str | None = None,
    employee_upn: str | None = None,
    employee_display_name: str | None = None,
) -> tuple[OutstandingAsset, ...]:
    events = store.list_events()
    supply_items: dict[str, OutstandingAsset] = {}
    returned: dict[str, int] = defaultdict(int)

    for event in events:
        if event.event_type == SUPPLY:
            if not _employee_matches(
                event,
                object_id=employee_object_id,
                upn=employee_upn,
                display_name=employee_display_name,
            ):
                continue
            for item in event.items:
                supply_items[item.item_id] = OutstandingAsset(
                    supply_item_id=item.item_id,
                    supply_event_id=event.event_id,
                    supplied_at=event.created_at,
                    item_kind=item.item_kind,
                    display_name=item.display_name,
                    serial=item.serial,
                    quantity_supplied=item.quantity,
                    quantity_returned=0,
                    employee_display_name=event.employee_display_name,
                    employee_upn=event.employee_upn,
                    employee_object_id=event.employee_object_id,
                    manufacturer=item.manufacturer,
                    model=item.model,
                    asset_identifier=item.asset_identifier,
                    intune_device_id=item.intune_device_id,
                )
        elif event.event_type == RETURN:
            for item in event.items:
                if item.source_supply_item_id:
                    returned[item.source_supply_item_id] += item.quantity

    remaining: list[OutstandingAsset] = []
    for item_id, asset in supply_items.items():
        qty_returned = returned.get(item_id, 0)
        leftover = asset.quantity_supplied - qty_returned
        if leftover <= 0:
            continue
        remaining.append(
            OutstandingAsset(
                supply_item_id=asset.supply_item_id,
                supply_event_id=asset.supply_event_id,
                supplied_at=asset.supplied_at,
                item_kind=asset.item_kind,
                display_name=asset.display_name,
                serial=asset.serial,
                quantity_supplied=asset.quantity_supplied,
                quantity_returned=qty_returned,
                employee_display_name=asset.employee_display_name,
                employee_upn=asset.employee_upn,
                employee_object_id=asset.employee_object_id,
                manufacturer=asset.manufacturer,
                model=asset.model,
                asset_identifier=asset.asset_identifier,
                intune_device_id=asset.intune_device_id,
            )
        )
    remaining.sort(
        key=lambda row: (
            row.employee_display_name.casefold(),
            row.supplied_at,
            row.display_name.casefold(),
        )
    )
    return tuple(remaining)


def outstanding_summaries(
    store: AssetHandoverStore,
) -> tuple[str, ...]:
    grouped: dict[tuple[str, str | None], list[OutstandingAsset]] = defaultdict(list)
    for asset in outstanding_assets(store):
        grouped[(asset.employee_display_name, asset.employee_upn)].append(asset)
    lines: list[str] = []
    for (name, _upn), assets in sorted(grouped.items(), key=lambda pair: pair[0][0].casefold()):
        parts = [_asset_label(asset) for asset in assets]
        lines.append(f"{name} → {', '.join(parts)}")
    return tuple(lines)


def _asset_label(asset: OutstandingAsset) -> str:
    serial = asset.serial or asset.asset_identifier
    if serial:
        return f"{asset.display_name} {serial}".strip()
    remaining = asset.quantity_remaining
    if remaining > 1:
        return f"{remaining} × {asset.display_name}"
    return asset.display_name


def _employee_matches(
    event,
    *,
    object_id: str | None,
    upn: str | None,
    display_name: str | None,
) -> bool:
    if object_id is None and upn is None and display_name is None:
        return True
    if object_id and event.employee_object_id:
        return event.employee_object_id.casefold() == object_id.casefold()
    if upn and event.employee_upn:
        return event.employee_upn.casefold() == upn.casefold()
    if display_name:
        return event.employee_display_name.casefold() == display_name.casefold()
    return False
