#!/usr/bin/env python3
"""Export Adaptive Card v2 copy-study variants (synthetic credentials only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mono365.teams.tap_card import (  # noqa: E402
    build_tap_adaptive_card,
    build_tap_adaptive_card_copy_study_variants,
    synthetic_tap_card_test_credentials,
)

OUT = ROOT / "docs" / "feature" / "teams-tap-card-v2"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    synthetic = synthetic_tap_card_test_credentials()
    production = build_tap_adaptive_card(synthetic)
    variants = build_tap_adaptive_card_copy_study_variants(synthetic)

    _write("adaptive-card-v2-production.json", production)
    for name, card in variants.items():
        _write(f"{name}.json", card)

    print(f"wrote {len(variants) + 1} card JSON files under {OUT}")
    return 0


def _write(filename: str, card: dict) -> None:
    path = OUT / filename
    path.write_text(
        json.dumps(
            {
                "_notice": (
                    "Synthetic TAP values only. Local JSON — not proof of Teams rendering."
                ),
                "adaptiveCard": card,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())
