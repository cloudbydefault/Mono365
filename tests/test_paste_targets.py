from datetime import datetime
from pathlib import Path

import pytest

from mono365.current_data.users import CurrentUserRepository
from mono365.reports.models import ReportSnapshot
from mono365.reports.table import CurrentReportRow, CurrentReportTable
from mono365.targets.paste import parse_pasted_identifiers, resolve_pasted_users


@pytest.mark.parametrize(
    "text",
    (
        "a@example.com\nb@example.com",
        "a@example.com,b@example.com",
        "a@example.com;b@example.com",
        "a@example.com\tb@example.com",
        " a@example.com \n\n b@example.com ",
    ),
)
def test_parse_supported_separators_and_whitespace(text: str) -> None:
    values, duplicates = parse_pasted_identifiers(text)

    assert values == ("a@example.com", "b@example.com")
    assert duplicates == 0


def test_parse_case_insensitive_duplicates() -> None:
    values, duplicates = parse_pasted_identifiers(
        "User@Example.com; user@example.COM; other@example.com"
    )

    assert values == ("User@Example.com", "other@example.com")
    assert duplicates == 1


def test_paste_resolution_reports_resolved_and_unresolved() -> None:
    snapshot = ReportSnapshot(
        Path("/reports/Entra_Users_Properties_20260923-100000.csv"),
        "Entra_Users_Properties",
        datetime(2026, 9, 23, 10, 0),
    )
    table = CurrentReportTable(
        snapshot,
        ("Id", "DisplayName", "UPN"),
        (
            CurrentReportRow.from_values(
                2,
                {"Id": "1", "DisplayName": "John Smith", "UPN": "john@contoso.com"},
            ),
        ),
        "utf-8",
        ",",
    )

    resolution = resolve_pasted_users(
        "john@contoso.com; typo@contoso.com; JOHN@CONTOSO.COM",
        CurrentUserRepository(table),
    )

    assert len(resolution.resolved_items) == 1
    assert resolution.resolved_items[0].user.display_name == "John Smith"
    assert tuple(item.input_value for item in resolution.unresolved_items) == (
        "typo@contoso.com",
    )
    assert resolution.duplicate_count == 1
    assert resolution.targets[0].primary_identifier == "john@contoso.com"
