"""Safe, read-only CSV loading for a catalog-selected current snapshot."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from mono365.reports.models import ReportSnapshot
from mono365.reports.table import (
    CurrentReportDecodeError,
    CurrentReportFormatError,
    CurrentReportRow,
    CurrentReportTable,
)


_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252")
_DELIMITERS = ",;\t"


class CurrentSnapshotReader:
    """Load one current CSV without evaluating or interpreting cell content."""

    def read(self, snapshot: ReportSnapshot) -> CurrentReportTable:
        text, encoding = _decode(snapshot.path)
        delimiter = _detect_delimiter(text, snapshot.path)
        reader = csv.reader(
            io.StringIO(text, newline=""),
            delimiter=delimiter,
            strict=True,
        )

        try:
            raw_headers = next(reader)
        except StopIteration as error:
            raise CurrentReportFormatError(
                f"{snapshot.path.name} is empty"
            ) from error
        except csv.Error as error:
            raise CurrentReportFormatError(
                f"Could not parse header in {snapshot.path.name}: {error}"
            ) from error

        headers = tuple(header.strip() for header in raw_headers)
        if not headers or all(not header for header in headers):
            raise CurrentReportFormatError(
                f"{snapshot.path.name} has no usable headers"
            )
        if any(not header for header in headers):
            raise CurrentReportFormatError(
                f"{snapshot.path.name} contains an empty header"
            )
        if len(set(headers)) != len(headers):
            raise CurrentReportFormatError(
                f"{snapshot.path.name} contains duplicate headers"
            )

        rows: list[CurrentReportRow] = []
        try:
            for line_number, values in enumerate(reader, start=2):
                if not values or all(not value.strip() for value in values):
                    continue
                if len(values) != len(headers):
                    raise CurrentReportFormatError(
                        f"{snapshot.path.name} row {line_number} has "
                        f"{len(values)} fields; expected {len(headers)}"
                    )
                rows.append(
                    CurrentReportRow.from_values(
                        line_number,
                        dict(zip(headers, values, strict=True)),
                    )
                )
        except csv.Error as error:
            raise CurrentReportFormatError(
                f"Could not parse {snapshot.path.name}: {error}"
            ) from error

        return CurrentReportTable(
            snapshot=snapshot,
            headers=headers,
            rows=tuple(rows),
            encoding=encoding,
            delimiter=delimiter,
        )


def _decode(path: Path) -> tuple[str, str]:
    try:
        payload = path.read_bytes()
    except OSError as error:
        raise CurrentReportDecodeError(f"Could not read {path}: {error}") from error

    for encoding in _ENCODINGS:
        try:
            return payload.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise CurrentReportDecodeError(
        f"{path.name} is not UTF-8 or a supported legacy Windows export"
    )


def _detect_delimiter(text: str, path: Path) -> str:
    sample = text[:16_384]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=_DELIMITERS)
    except csv.Error as error:
        first_line = sample.splitlines()[0] if sample.splitlines() else ""
        counts = {delimiter: first_line.count(delimiter) for delimiter in _DELIMITERS}
        delimiter = max(counts, key=counts.get)
        if counts[delimiter] == 0:
            raise CurrentReportFormatError(
                f"Could not detect CSV delimiter in {path.name}"
            ) from error
        return delimiter
    return dialect.delimiter
