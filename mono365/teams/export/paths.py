"""Safe output paths for Teams export."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from mono365.teams.export.errors import TeamsExportPathError

_UNSAFE_SEGMENT = re.compile(r"[^\w.\-]+", re.ASCII)


def safe_chat_filename(chat_id: str) -> str:
    trimmed = chat_id.strip()
    if not trimmed:
        return "unknown-chat"
    safe = _UNSAFE_SEGMENT.sub("_", trimmed)
    if ".." in safe or safe.startswith(("/", "\\")):
        raise TeamsExportPathError("Unsafe chat id for export path.")
    if len(safe) > 180:
        safe = safe[:180]
    return f"{safe}.html"


def resolve_under_root(root: Path, *parts: str) -> Path:
    candidate = root.joinpath(*parts).resolve()
    root_resolved = root.resolve()
    if root_resolved not in candidate.parents and candidate != root_resolved:
        raise TeamsExportPathError("Export path escapes output root.")
    return candidate


def prepare_staging_dir(output_root: Path) -> Path:
    output_root = output_root.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    final_marker = output_root / ".export-complete"
    if final_marker.exists():
        raise TeamsExportPathError(
            "Output folder already contains a complete export. Choose a new folder."
        )
    staging = output_root / f".staging-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    return staging


def finalize_staging_dir(staging: Path, output_root: Path) -> Path:
    marker = staging / ".export-complete"
    marker.write_text("complete\n", encoding="utf-8")
    return staging


def mark_staging_cancelled(staging: Path) -> None:
    (staging / ".export-cancelled").write_text("cancelled\n", encoding="utf-8")


def mark_staging_failed(staging: Path, reason: str) -> None:
    (staging / ".export-failed").write_text(reason[:500] + "\n", encoding="utf-8")