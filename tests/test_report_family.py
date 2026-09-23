from datetime import datetime
from pathlib import Path

import pytest

from mono365.reports.family import parse_report_filename


@pytest.mark.parametrize(
    ("filename", "expected_family", "expected_timestamp"),
    (
        (
            "Entra_Users_Properties_20260610-041113.csv",
            "Entra_Users_Properties",
            datetime(2026, 6, 10, 4, 11, 13),
        ),
        (
            "Intune_Devices_Autopilot_20260517_103817.csv",
            "Intune_Devices_Autopilot",
            datetime(2026, 5, 17, 10, 38, 17),
        ),
    ),
)
def test_parse_compatible_snapshot_filename(
    filename: str,
    expected_family: str,
    expected_timestamp: datetime,
) -> None:
    result = parse_report_filename(Path("/snapshot/folder") / filename)

    assert result.family == expected_family
    assert result.captured_at == expected_timestamp


@pytest.mark.parametrize(
    "filename",
    (
        "Entra_Users.csv",
        "Entra_Users_20261310-041113.csv",
        "Entra_Users_20260610-251113.csv",
        "Entra_Users_20260610-041113.json",
    ),
)
def test_reject_invalid_snapshot_filename(filename: str) -> None:
    with pytest.raises(ValueError):
        parse_report_filename(filename)
