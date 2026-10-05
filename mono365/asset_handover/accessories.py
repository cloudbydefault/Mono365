"""Accessory quantity helpers for Asset Handover drafts."""

from __future__ import annotations

from collections.abc import Mapping

from mono365.asset_handover.catalog import OTHER_ACCESSORY, PREDEFINED_ACCESSORIES
from mono365.asset_handover.models import HandoverItemDraft, HandoverValidationError
from mono365.asset_handover.service import item_accessory


def build_accessory_drafts(
    quantities: Mapping[str, int],
    *,
    other_text: str = "",
) -> list[HandoverItemDraft]:
    drafts: list[HandoverItemDraft] = []
    for name in PREDEFINED_ACCESSORIES:
        quantity = int(quantities.get(name, 0))
        if quantity <= 0:
            continue
        if name == OTHER_ACCESSORY:
            custom = other_text.strip()
            if not custom:
                raise HandoverValidationError("Enter a description for Other.")
            drafts.append(
                item_accessory(name, quantity=quantity, custom_text=custom)
            )
        else:
            drafts.append(item_accessory(name, quantity=quantity))
    return drafts
