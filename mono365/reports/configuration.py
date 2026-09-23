"""Resolve typed settings into a filesystem report source."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.reports.models import ReportSourceState


@dataclass(frozen=True, slots=True)
class ResolvedReportSource:
    """A configured source and its current filesystem availability."""

    mode: ReportSourceMode
    directory: Path | None
    label: str
    state: ReportSourceState
    detail: str


def resolve_report_source(
    settings: AppSettings,
    paths: AppPaths,
) -> ResolvedReportSource:
    """Resolve local or external settings without creating directories."""

    if settings.report_source_mode is ReportSourceMode.LOCAL:
        return _resolve_directory(
            mode=ReportSourceMode.LOCAL,
            directory=paths.reports,
            label="Mono365 local",
        )

    configured_path = settings.external_report_source
    if configured_path is None:
        return ResolvedReportSource(
            mode=ReportSourceMode.EXTERNAL,
            directory=None,
            label="Shared reports",
            state=ReportSourceState.NOT_CONFIGURED,
            detail="Choose an external report folder.",
        )

    return _resolve_directory(
        mode=ReportSourceMode.EXTERNAL,
        directory=Path(configured_path).expanduser(),
        label="Shared reports",
    )


def _resolve_directory(
    *,
    mode: ReportSourceMode,
    directory: Path,
    label: str,
) -> ResolvedReportSource:
    try:
        exists = directory.exists()
        is_directory = directory.is_dir()
    except OSError as error:
        return ResolvedReportSource(
            mode=mode,
            directory=directory,
            label=label,
            state=ReportSourceState.UNAVAILABLE,
            detail=f"Source cannot be accessed: {error}",
        )

    if not exists:
        detail = "Configured report folder does not exist."
        state = ReportSourceState.UNAVAILABLE
    elif not is_directory:
        detail = "Configured report source is not a directory."
        state = ReportSourceState.UNAVAILABLE
    else:
        detail = "Report folder is available."
        state = ReportSourceState.AVAILABLE

    return ResolvedReportSource(
        mode=mode,
        directory=directory,
        label=label,
        state=state,
        detail=detail,
    )
