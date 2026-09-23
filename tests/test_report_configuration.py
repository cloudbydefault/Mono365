from pathlib import Path

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.reports.configuration import resolve_report_source
from mono365.reports.models import ReportSourceState


def test_default_local_source_uses_application_reports_folder(
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app-data")
    paths.reports.mkdir(parents=True)

    source = resolve_report_source(AppSettings(), paths)

    assert source.directory == paths.reports
    assert source.label == "Mono365 local"
    assert source.state is ReportSourceState.AVAILABLE


def test_configured_external_source_is_available(tmp_path: Path) -> None:
    external = tmp_path / "shared"
    external.mkdir()
    settings = AppSettings(
        report_source_mode=ReportSourceMode.EXTERNAL,
        external_report_source=str(external),
    )

    source = resolve_report_source(settings, AppPaths(tmp_path / "app-data"))

    assert source.directory == external
    assert source.label == "Shared reports"
    assert source.state is ReportSourceState.AVAILABLE


def test_missing_external_source_is_unavailable(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    settings = AppSettings(
        report_source_mode=ReportSourceMode.EXTERNAL,
        external_report_source=str(missing),
    )

    source = resolve_report_source(settings, AppPaths(tmp_path / "app-data"))

    assert source.state is ReportSourceState.UNAVAILABLE
    assert "does not exist" in source.detail


def test_external_mode_without_path_is_not_configured(tmp_path: Path) -> None:
    settings = AppSettings(report_source_mode=ReportSourceMode.EXTERNAL)

    source = resolve_report_source(settings, AppPaths(tmp_path / "app-data"))

    assert source.directory is None
    assert source.state is ReportSourceState.NOT_CONFIGURED
