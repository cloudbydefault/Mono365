#!/usr/bin/env python3
"""Capture Revoke TAP Tools view for visual review (offscreen)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from mono365.ui.theme import apply_theme
from mono365.ui.views.tap_revoke import TapRevokeView


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    view = TapRevokeView()
    view.set_graph_policy(connected=True, tap_readwrite=True, tenant_id="11111111-1111-4111-8111-111111111111")
    view.resize(920, 720)
    view.show()
    output = (
        Path(__file__).resolve().parents[1]
        / "docs/feature/revoke-temporary-access-pass/tap-revoke-view-920x720.png"
    )
    view.grab().save(str(output))
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
