"""Loaded data from one catalog-selected current report snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from mono365.reports.models import ReportSnapshot


class CurrentReportError(RuntimeError):
    """Base error for loading current snapshot table data."""


class CurrentReportUnavailableError(CurrentReportError):
    """The requested family has no selected current snapshot."""


class CurrentReportDecodeError(CurrentReportError):
    """The selected snapshot cannot be decoded safely."""


class CurrentReportFormatError(CurrentReportError):
    """The selected snapshot does not contain a usable tabular header."""


@dataclass(frozen=True, slots=True)
class CurrentReportRow:
    """Immutable access to one source row and its original row number."""

    number: int
    values: Mapping[str, str]

    @classmethod
    def from_values(
        cls,
        number: int,
        values: Mapping[str, str],
    ) -> CurrentReportRow:
        return cls(number=number, values=MappingProxyType(dict(values)))


@dataclass(frozen=True, slots=True)
class CurrentReportTable:
    """Rows loaded lazily from exactly one current catalog snapshot."""

    snapshot: ReportSnapshot
    headers: tuple[str, ...]
    rows: tuple[CurrentReportRow, ...]
    encoding: str
    delimiter: str

    @property
    def family(self) -> str:
        return self.snapshot.family

    @property
    def row_count(self) -> int:
        return len(self.rows)
