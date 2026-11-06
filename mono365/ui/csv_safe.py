"""CSV helpers — mitigate spreadsheet formula injection when exporting untrusted text."""

from __future__ import annotations


def csv_formula_safe_cell(value: str | None) -> str:
    """Prefix cells that could be interpreted as formulas by Excel/Sheets.

    Applies only at export time; does not mutate persisted data.
    Leading UTF-8 BOM, whitespace, and control characters are stripped for the check.
    """
    if value is None:
        return ""
    text = value.replace("\ufeff", "")
    stripped = text.lstrip()
    if not stripped:
        return text
    first = stripped[0]
    if first in "=-+@\t\r\n":
        return "'" + text
    return text
