from datetime import datetime
from pathlib import Path

from mono365.core.settings import ReportSourceMode
from mono365.reports.configuration import ResolvedReportSource
from mono365.reports.models import ReportSourceState
from mono365.reports.source import FilesystemReportSource


FIXED_NOW = datetime(2026, 9, 23, 22, 0, 0)


def _source(directory: Path) -> FilesystemReportSource:
    return FilesystemReportSource(
        ResolvedReportSource(
            mode=ReportSourceMode.EXTERNAL,
            directory=directory,
            label="Shared reports",
            state=ReportSourceState.AVAILABLE,
            detail="Report folder is available.",
        ),
        clock=lambda: FIXED_NOW,
    )


def test_empty_folder_is_valid_empty_catalog(tmp_path: Path) -> None:
    catalog = _source(tmp_path).scan()

    assert catalog.source_state is ReportSourceState.AVAILABLE
    assert catalog.family_count == 0
    assert catalog.total_compatible_snapshots == 0
    assert catalog.skipped_file_count == 0


def test_discovery_selects_latest_per_family_and_ignores_invalid_files(
    tmp_path: Path,
) -> None:
    names = (
        "Entra_Users_Properties_20260920-010000.csv",
        "Entra_Users_Properties_20260922-010000.csv",
        "Intune_Devices_Autopilot_20260517_103817.csv",
        "README.txt",
        "something.csv",
        "broken_20261399-999999.csv",
        "Entra_Users_Properties_20260923-010000.json",
        ".DS_Store",
    )
    for name in names:
        (tmp_path / name).write_text("content must not be parsed", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "Exchange_SharedMailboxes_20260923-010000.csv").touch()

    catalog = _source(tmp_path).scan()

    assert catalog.family_count == 2
    assert catalog.total_compatible_snapshots == 3
    assert catalog.skipped_file_count == 5
    assert tuple(snapshot.family for snapshot in catalog.snapshots) == (
        "Entra_Users_Properties",
        "Intune_Devices_Autopilot",
    )
    assert catalog.snapshot_for("Entra_Users_Properties") is not None
    assert (
        catalog.snapshot_for("Entra_Users_Properties").path.name
        == "Entra_Users_Properties_20260922-010000.csv"
    )
    assert catalog.snapshot_for("Exchange_SharedMailboxes") is None
    assert catalog.newest_snapshot_timestamp == datetime(2026, 9, 22, 1, 0, 0)
    assert catalog.oldest_current_snapshot_timestamp == datetime(
        2026,
        5,
        17,
        10,
        38,
        17,
    )


def test_equal_timestamp_uses_lexicographically_first_filename(
    tmp_path: Path,
) -> None:
    hyphen = tmp_path / "Entra_Users_20260923-010000.csv"
    underscore = tmp_path / "Entra_Users_20260923_010000.csv"
    underscore.touch()
    hyphen.touch()

    catalog = _source(tmp_path).scan()

    assert catalog.total_compatible_snapshots == 2
    assert catalog.family_count == 1
    assert catalog.snapshots[0].path == hyphen


def test_discovery_never_opens_csv_contents(
    tmp_path: Path,
    monkeypatch,
) -> None:
    snapshot = tmp_path / "Exchange_SharedMailboxes_20260920-020000.csv"
    snapshot.write_text("not,a,real,csv", encoding="utf-8")

    def fail_if_opened(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("CSV content was opened")

    monkeypatch.setattr("builtins.open", fail_if_opened)

    catalog = _source(tmp_path).scan()

    assert catalog.family_count == 1
    assert catalog.snapshots[0].row_count is None
    assert catalog.snapshots[0].headers is None
