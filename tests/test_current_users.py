from datetime import datetime
from pathlib import Path

from mono365.current_data.users import CurrentUserRepository
from mono365.reports.models import ReportSnapshot
from mono365.reports.table import CurrentReportRow, CurrentReportTable


def _table(rows: list[dict[str, str]]) -> CurrentReportTable:
    snapshot = ReportSnapshot(
        Path("/reports/Entra_Users_Properties_20260923-100000.csv"),
        "Entra_Users_Properties",
        datetime(2026, 9, 23, 10, 0),
    )
    headers = tuple(rows[0]) if rows else ()
    return CurrentReportTable(
        snapshot=snapshot,
        headers=headers,
        rows=tuple(
            CurrentReportRow.from_values(index + 2, row)
            for index, row in enumerate(rows)
        ),
        encoding="utf-8",
        delimiter=",",
    )


def test_upn_normalization_stable_id_and_partial_search() -> None:
    repository = CurrentUserRepository(
        _table(
            [
                {
                    "Id": "USER-1",
                    "DisplayName": "Alex Morgan",
                    "UserPrincipalName": "Alex@Example.COM",
                    "Department": "Operations",
                },
                {
                    "Id": "USER-2",
                    "DisplayName": "Jamie Smith",
                    "UserPrincipalName": "jamie@example.com",
                    "Department": "Finance",
                },
            ]
        )
    )

    assert repository.by_upn("  alex@example.com ") is not None
    assert repository.by_object_id("user-1").display_name == "Alex Morgan"
    assert repository.search("morg")[0].upn == "Alex@Example.COM"
    assert repository.search("alex operations")[0].object_id == "USER-1"


def test_duplicate_upn_is_not_resolved_ambiguously() -> None:
    repository = CurrentUserRepository(
        _table(
            [
                {"Id": "1", "UPN": "duplicate@example.com"},
                {"Id": "2", "UPN": "DUPLICATE@example.com"},
            ]
        )
    )

    assert repository.by_upn("duplicate@example.com") is None
    assert "duplicate@example.com" in repository.duplicate_identifiers


def test_missing_optional_columns_produce_none() -> None:
    repository = CurrentUserRepository(_table([{"UPN": "a@example.com"}]))

    user = repository.users[0]
    assert user.object_id is None
    assert user.department is None
    assert user.account_enabled is None
    assert user.raw_values["UPN"] == "a@example.com"


def test_activity_enrichment_uses_stable_id() -> None:
    properties = _table(
        [{"Id": "USER-1", "UPN": "a@example.com", "DisplayName": "A"}]
    )
    activity_snapshot = ReportSnapshot(
        Path("/reports/Entra_Users_Activity_20260923-110000.csv"),
        "Entra_Users_Activity",
        datetime(2026, 9, 23, 11, 0),
    )
    activity = CurrentReportTable(
        activity_snapshot,
        ("UserId", "UPN", "LastSuccessfulSignInDateTime"),
        (
            CurrentReportRow.from_values(
                2,
                {
                    "UserId": "USER-1",
                    "UPN": "changed@example.com",
                    "LastSuccessfulSignInDateTime": "2026-09-22T08:30:00",
                },
            ),
        ),
        "utf-8",
        ",",
    )

    repository = CurrentUserRepository(properties, (activity,))

    assert repository.users[0].last_activity == "2026-09-22T08:30:00"
