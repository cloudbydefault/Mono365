from datetime import datetime
from pathlib import Path

import pytest

from mono365.reports.models import ReportSnapshot
from mono365.reports.reader import CurrentSnapshotReader
from mono365.reports.table import CurrentReportFormatError


def _snapshot(path: Path, family: str = "Entra_Users_Properties") -> ReportSnapshot:
    return ReportSnapshot(path, family, datetime(2026, 9, 23, 10, 0))


@pytest.mark.parametrize(
    ("encoding", "delimiter"),
    (
        ("utf-8-sig", ","),
        ("utf-8", ";"),
        ("utf-8", "\t"),
        ("cp1252", ","),
    ),
)
def test_reader_supports_encodings_and_delimiters(
    tmp_path: Path,
    encoding: str,
    delimiter: str,
) -> None:
    path = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    path.write_bytes(
        f"DisplayName{delimiter}UPN\nJérôme{delimiter}user@example.com\n".encode(
            encoding
        )
    )

    table = CurrentSnapshotReader().read(_snapshot(path))

    assert table.headers == ("DisplayName", "UPN")
    assert table.rows[0].values["DisplayName"] == "Jérôme"
    assert table.delimiter == delimiter


def test_reader_reports_malformed_row_width(tmp_path: Path) -> None:
    path = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    path.write_text("Name,UPN\nOnly one value\n", encoding="utf-8")

    with pytest.raises(CurrentReportFormatError, match="row 2"):
        CurrentSnapshotReader().read(_snapshot(path))


def test_reader_rejects_duplicate_headers(tmp_path: Path) -> None:
    path = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    path.write_text("UPN,UPN\na@example.com,b@example.com\n", encoding="utf-8")

    with pytest.raises(CurrentReportFormatError, match="duplicate headers"):
        CurrentSnapshotReader().read(_snapshot(path))


def test_reader_rejects_unclosed_quoted_field(tmp_path: Path) -> None:
    path = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    path.write_text('Name,UPN\n"Unclosed,a@example.com\n', encoding="utf-8")

    with pytest.raises(CurrentReportFormatError, match="Could not parse"):
        CurrentSnapshotReader().read(_snapshot(path))
