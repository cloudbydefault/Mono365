"""Deterministic Asset Handover PDF filenames."""

from __future__ import annotations

import re
from pathlib import Path

from mono365.asset_handover.models import HandoverEvent

_NON_SLUG = re.compile(r"[^A-Za-z0-9]+")


def slugify_name(value: str) -> str:
    slug = _NON_SLUG.sub("-", value.strip()).strip("-")
    return slug or "employee"


def short_event_id(event_id: str) -> str:
    return event_id.replace("-", "")[:8]


def pdf_basename(event: HandoverEvent) -> str:
    date = event.created_at[:10]
    name = slugify_name(event.employee_display_name)
    return f"{date}_{event.event_type}_{name}_{short_event_id(event.event_id)}.pdf"


def allocate_pdf_path(directory: Path, event: HandoverEvent) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / pdf_basename(event)
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    index = 2
    while True:
        alt = directory / f"{stem}-{index}{suffix}"
        if not alt.exists():
            return alt
        index += 1
