"""Frozen export time window serialization and fingerprints."""

from __future__ import annotations

import hashlib
import json

from mono365.teams.export.models import FrozenExportWindow


def frozen_window_fingerprint(window: FrozenExportWindow) -> str:
    payload = {
        "frozen_at_utc": window.frozen_at_utc.isoformat(),
        "created_start_utc": (
            window.created_start_utc.isoformat() if window.created_start_utc else None
        ),
        "created_end_exclusive_utc": (
            window.created_end_exclusive_utc.isoformat()
            if window.created_end_exclusive_utc
            else None
        ),
        "graph_last_modified_lower_utc": window.graph_last_modified_lower_utc.isoformat(),
        "local_timezone": window.local_timezone,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()