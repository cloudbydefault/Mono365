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


def _multi_user_table() -> CurrentReportTable:
    return _table(
        [
            {
                "Id": "USER-STEPHEN",
                "DisplayName": "Stephen Wilson",
                "UserPrincipalName": "stephen.wilson@example.com",
            },
            {
                "Id": "USER-JANE",
                "DisplayName": "Jane Dupont",
                "UserPrincipalName": "jane.dupont@example.com",
            },
            {
                "Id": "USER-JONATHAN",
                "DisplayName": "Jonathan Duthil",
                "UserPrincipalName": "jonathan.duthil@example.com",
            },
            {
                "Id": "USER-SMITH",
                "DisplayName": "Robert Smith",
                "UserPrincipalName": "robert.smith@example.com",
            },
        ]
    )


def test_single_token_search() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    assert len(repository.search("dupont")) == 1
    assert repository.search("dupont")[0].object_id == "USER-JANE"


def test_two_word_name_combined_match() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    matches = repository.search("Jonathan Duthil")
    assert len(matches) == 1
    assert matches[0].object_id == "USER-JONATHAN"


def test_multi_search_fallback_or_union() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    matches = repository.search("duthil stephen")
    ids = {user.object_id for user in matches}
    assert ids == {"USER-STEPHEN", "USER-JONATHAN"}
    outcome = repository.search_result("duthil stephen")
    assert outcome.multi_search is True
    assert outcome.term_count == 2


def test_three_surname_union() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    matches = repository.search("duthil stephen dupont")
    ids = {user.object_id for user in matches}
    assert ids == {"USER-JONATHAN", "USER-STEPHEN", "USER-JANE"}


def test_comma_separated_terms() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    matches = repository.search("duthil, stephen, dupont")
    assert len(matches) == 3


def test_semicolon_separated_terms() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    assert len(repository.search("duthil; dupont")) == 2


def test_tab_separated_terms() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    assert len(repository.search("duthil\tdupont")) == 2


def test_newline_separated_terms() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    assert len(repository.search("duthil\ndupont")) == 2


def test_explicit_multi_word_segments() -> None:
    repository = CurrentUserRepository(
        _table(
            [
                {
                    "Id": "USER-JONATHAN",
                    "DisplayName": "Jonathan Duthil",
                    "UserPrincipalName": "jonathan@example.com",
                },
                {
                    "Id": "USER-SMITH",
                    "DisplayName": "Stephen Smith",
                    "UserPrincipalName": "stephen.smith@example.com",
                },
            ]
        )
    )
    matches = repository.search("Jonathan Duthil; Stephen Smith")
    assert [user.object_id for user in matches] == ["USER-JONATHAN", "USER-SMITH"]


def test_duplicate_user_appears_once_in_union() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    matches = repository.search("stephen, stephen.wilson@example.com")
    assert len(matches) == 1
    assert matches[0].object_id == "USER-STEPHEN"


def test_union_preserves_query_order() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    matches = repository.search("dupont, duthil")
    assert [user.object_id for user in matches] == ["USER-JANE", "USER-JONATHAN"]


def test_empty_search_returns_all_users() -> None:
    repository = CurrentUserRepository(_multi_user_table())
    assert len(repository.search("")) == len(repository.users)
    assert repository.search_result("").multi_search is False


def test_department_combined_search_still_works() -> None:
    repository = CurrentUserRepository(
        _table(
            [
                {
                    "Id": "USER-1",
                    "DisplayName": "Alex Morgan",
                    "UserPrincipalName": "Alex@Example.COM",
                    "Department": "Operations",
                },
            ]
        )
    )
    assert repository.search("alex operations")[0].object_id == "USER-1"
