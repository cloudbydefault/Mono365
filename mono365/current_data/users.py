"""Current snapshot user inventory and search repository."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from mono365.current_data import adapters
from mono365.current_data.models import SnapshotProvenance, UserSummary
from mono365.reports.table import CurrentReportTable

_EXPLICIT_SEPARATOR = re.compile(r"[\n\r,;\t]+")


@dataclass(frozen=True, slots=True)
class UserSearchResult:
    users: tuple[UserSummary, ...]
    multi_search: bool
    term_count: int


class CurrentUserRepository:
    """Normalized, searchable users from the current properties snapshot."""

    def __init__(
        self,
        table: CurrentReportTable,
        enrichments: tuple[CurrentReportTable, ...] = (),
    ) -> None:
        users = [_adapt_user(table, row) for row in table.rows]
        _enrich_activity(users, enrichments)
        self._users = tuple(users)
        self._by_object_id: dict[str, UserSummary] = {}
        self._by_upn: dict[str, UserSummary] = {}
        self._search_text: dict[int, str] = {}
        self._duplicates: set[str] = set()

        for user in self._users:
            object_id = adapters.normalize_identifier(user.object_id)
            upn = adapters.normalize_identifier(user.upn)
            if object_id:
                _index_unique(self._by_object_id, object_id, user, self._duplicates)
            if upn:
                _index_unique(self._by_upn, upn, user, self._duplicates)
            self._search_text[id(user)] = " ".join(
                value.casefold()
                for value in (
                    user.display_name,
                    user.upn,
                    user.mail,
                    user.object_id,
                    user.department,
                    user.job_title,
                )
                if value
            )

    @property
    def users(self) -> tuple[UserSummary, ...]:
        return self._users

    @property
    def duplicate_identifiers(self) -> frozenset[str]:
        return frozenset(self._duplicates)

    def by_object_id(self, object_id: str) -> UserSummary | None:
        return self._by_object_id.get(object_id.strip().casefold())

    def by_upn(self, upn: str) -> UserSummary | None:
        return self._by_upn.get(upn.strip().casefold())

    def search(self, query: str, *, limit: int | None = None) -> tuple[UserSummary, ...]:
        return self.search_result(query, limit=limit).users

    def search_result(self, query: str, *, limit: int | None = None) -> UserSearchResult:
        explicit_segments = _explicit_segments(query)
        if explicit_segments is not None:
            users = self._union_segments(explicit_segments)
            multi = len(explicit_segments) > 1
            result = UserSearchResult(
                users,
                multi,
                len(explicit_segments) if multi else 0,
            )
            return _apply_limit(result, limit)

        stripped = query.strip()
        if not stripped:
            result = UserSearchResult(self._users, False, 0)
            return _apply_limit(result, limit)

        terms = tuple(part.casefold() for part in stripped.split() if part)
        combined = self._combined_match(terms)
        if combined:
            return _apply_limit(UserSearchResult(combined, False, 0), limit)

        if len(terms) >= 2:
            segments = [part for part in stripped.split() if part.strip()]
            users = self._union_segments(segments)
            return _apply_limit(
                UserSearchResult(users, True, len(segments)),
                limit,
            )

        return _apply_limit(UserSearchResult((), False, 0), limit)

    def _combined_match(self, terms: tuple[str, ...]) -> tuple[UserSummary, ...]:
        if not terms:
            return self._users
        return tuple(
            user
            for user in self._users
            if all(term in self._search_text[id(user)] for term in terms)
        )

    def _combined_segment(self, segment: str) -> tuple[UserSummary, ...]:
        terms = tuple(part.casefold() for part in segment.split() if part)
        return self._combined_match(terms)

    def _union_segments(self, segments: Iterable[str]) -> tuple[UserSummary, ...]:
        seen: set[str] = set()
        ordered: list[UserSummary] = []
        for segment in segments:
            for user in self._combined_segment(segment):
                key = _user_dedupe_key(user)
                if key in seen:
                    continue
                seen.add(key)
                ordered.append(user)
        return tuple(ordered)


def _explicit_segments(query: str) -> tuple[str, ...] | None:
    if not _EXPLICIT_SEPARATOR.search(query):
        return None
    return tuple(part.strip() for part in _EXPLICIT_SEPARATOR.split(query) if part.strip())


def _user_dedupe_key(user: UserSummary) -> str:
    object_id = adapters.normalize_identifier(user.object_id)
    if object_id:
        return f"id:{object_id}"
    upn = adapters.normalize_identifier(user.upn)
    if upn:
        return f"upn:{upn}"
    return (
        f"row:{user.provenance.family}:{user.provenance.source_row}:"
        f"{user.display_name or ''}:{user.mail or ''}"
    )


def _apply_limit(result: UserSearchResult, limit: int | None) -> UserSearchResult:
    if limit is None:
        return result
    return UserSearchResult(
        result.users[:limit],
        result.multi_search,
        result.term_count,
    )


def _adapt_user(table: CurrentReportTable, row: object) -> UserSummary:
    from mono365.reports.table import CurrentReportRow

    assert isinstance(row, CurrentReportRow)
    values = row.values
    return UserSummary(
        object_id=adapters.value(values, adapters.USER_OBJECT_ID),
        display_name=adapters.value(values, adapters.USER_DISPLAY_NAME),
        upn=adapters.value(values, adapters.USER_UPN),
        mail=adapters.value(values, adapters.USER_MAIL),
        account_enabled=adapters.boolean_value(values, adapters.USER_ENABLED),
        user_type=adapters.value(values, adapters.USER_TYPE),
        department=adapters.value(values, adapters.USER_DEPARTMENT),
        job_title=adapters.value(values, adapters.USER_JOB_TITLE),
        manager=adapters.value(values, adapters.USER_MANAGER),
        created_at=adapters.value(values, adapters.USER_CREATED),
        last_activity=adapters.value(values, adapters.USER_ACTIVITY),
        provenance=SnapshotProvenance(
            family=table.family,
            snapshot_path=table.snapshot.path,
            captured_at=table.snapshot.captured_at,
            source_row=row.number,
        ),
        raw_values=values,
    )


def _index_unique(
    index: dict[str, UserSummary],
    key: str,
    user: UserSummary,
    duplicates: set[str],
) -> None:
    if key in index:
        duplicates.add(key)
        index.pop(key, None)
    elif key not in duplicates:
        index[key] = user


def _enrich_activity(
    users: list[UserSummary],
    tables: tuple[CurrentReportTable, ...],
) -> None:
    by_id = _unique_positions(users, lambda user: user.object_id)
    by_upn = _unique_positions(users, lambda user: user.upn)
    for table in tables:
        for row in table.rows:
            activity = adapters.value(row.values, adapters.USER_ACTIVITY)
            if activity is None:
                continue
            object_id = adapters.normalize_identifier(
                adapters.value(row.values, adapters.USER_OBJECT_ID)
            )
            upn = adapters.normalize_identifier(
                adapters.value(row.values, adapters.USER_UPN)
            )
            position = by_id.get(object_id) if object_id else None
            if position is None and upn:
                position = by_upn.get(upn)
            if position is not None:
                users[position] = replace(users[position], last_activity=activity)


def _unique_positions(
    users: list[UserSummary],
    getter: Callable[[UserSummary], str | None],
) -> dict[str, int]:
    result: dict[str, int] = {}
    duplicates: set[str] = set()
    for position, user in enumerate(users):
        value = adapters.normalize_identifier(getter(user))
        if value is None:
            continue
        if value in result:
            result.pop(value, None)
            duplicates.add(value)
        elif value not in duplicates:
            result[value] = position
    return result
