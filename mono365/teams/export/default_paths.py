"""Default on-disk locations for Teams chat exports."""

from __future__ import annotations

from pathlib import Path


def suggested_teams_export_root() -> Path:
    home = Path.home()
    documents = home / "Documents"
    if documents.is_dir():
        return documents / "TeamsExports"
    return home / "TeamsExports"