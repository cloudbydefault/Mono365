"""Human-readable summaries for report catalog state."""

from __future__ import annotations

from mono365.reports.models import (
    CurrentSnapshotCatalog,
    FreshnessState,
    ReportSourceState,
)


def format_settings_scan_summary(catalog: CurrentSnapshotCatalog) -> str:
    """Summarize a transient or saved source scan for Settings feedback."""

    if catalog.source_state is ReportSourceState.NOT_CONFIGURED:
        return "Report source is not configured."
    if catalog.source_state is ReportSourceState.UNAVAILABLE:
        message = catalog.warnings[0] if catalog.warnings else "Source unavailable."
        return f"Folder unavailable · {message}"
    if catalog.family_count == 0:
        return "Folder available · No compatible snapshots"

    freshness = catalog.freshness(now=catalog.scanned_at)
    freshness_label = {
        FreshnessState.NO_DATA: "No data",
        FreshnessState.FRESH: "Fresh",
        FreshnessState.AGING: "Aging",
        FreshnessState.STALE: "Stale",
    }[freshness]
    return (
        f"Folder available · {catalog.family_count} families · "
        f"{catalog.total_compatible_snapshots} compatible snapshots · "
        f"{freshness_label}"
    )
