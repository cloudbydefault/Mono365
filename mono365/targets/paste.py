"""Reusable parsing and current-snapshot resolution for pasted user targets."""

from __future__ import annotations

import re
from dataclasses import dataclass

from mono365.current_data.models import UserSummary
from mono365.current_data.users import CurrentUserRepository
from mono365.targets.models import TargetIdentity


_SEPARATOR = re.compile(r"[\n\r,;\t]+")


@dataclass(frozen=True, slots=True)
class PasteResolutionItem:
    input_value: str
    user: UserSummary | None

    @property
    def resolved(self) -> bool:
        return self.user is not None


@dataclass(frozen=True, slots=True)
class PasteResolution:
    items: tuple[PasteResolutionItem, ...]
    duplicate_count: int

    @property
    def resolved_items(self) -> tuple[PasteResolutionItem, ...]:
        return tuple(item for item in self.items if item.resolved)

    @property
    def unresolved_items(self) -> tuple[PasteResolutionItem, ...]:
        return tuple(item for item in self.items if not item.resolved)

    @property
    def targets(self) -> tuple[TargetIdentity, ...]:
        return tuple(
            TargetIdentity.from_user(item.user)
            for item in self.resolved_items
            if item.user is not None
        )


def parse_pasted_identifiers(text: str) -> tuple[tuple[str, ...], int]:
    values: list[str] = []
    seen: set[str] = set()
    duplicate_count = 0
    for token in _SEPARATOR.split(text):
        value = token.strip()
        if not value:
            continue
        normalized = value.casefold()
        if normalized in seen:
            duplicate_count += 1
            continue
        seen.add(normalized)
        values.append(value)
    return tuple(values), duplicate_count


def resolve_pasted_users(
    text: str,
    repository: CurrentUserRepository,
) -> PasteResolution:
    values, duplicate_count = parse_pasted_identifiers(text)
    return PasteResolution(
        items=tuple(
            PasteResolutionItem(value, repository.by_upn(value))
            for value in values
        ),
        duplicate_count=duplicate_count,
    )
