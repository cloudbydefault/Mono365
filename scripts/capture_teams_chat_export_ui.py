"""Capture synthetic UI screenshots for Teams Chat Export (developer workstation)."""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig
from mono365.ui.theme import apply_theme
from mono365.ui.views.tools import ToolsView


def main() -> int:
    out = Path(__file__).resolve().parents[1] / "docs" / "feature" / "teams-chat-export" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    apply_theme(app)
    tools = ToolsView()
    tools.resize(1100, 820)
    tools.show()
    tools._stack.setCurrentWidget(tools._hub)
    tools.grab().save(str(out / "01-tools-hub.png"))
    tools.open_teams_chat_export()
    export = tools.teams_chat_export_view
    export.set_deployment_context(None, TeamsExportDeploymentConfig())
    export.grab().save(str(out / "02-export-setup.png"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())