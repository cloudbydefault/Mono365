"""CSV formula injection mitigation for exports."""

from mono365.ui.csv_safe import csv_formula_safe_cell


def test_prefixes_dangerous_formula_starts() -> None:
    assert csv_formula_safe_cell("=cmd|") == "'=cmd|"
    assert csv_formula_safe_cell("+123") == "'+123"
    assert csv_formula_safe_cell("-1+2") == "'-1+2"
    assert csv_formula_safe_cell("@sum(A:A)") == "'@sum(A:A)"


def test_leading_whitespace_before_formula() -> None:
    assert csv_formula_safe_cell("  \t=evil") == "'  \t=evil"


def test_bom_before_equals() -> None:
    assert csv_formula_safe_cell("\ufeff=1").startswith("'")


def test_plain_text_unchanged() -> None:
    assert csv_formula_safe_cell("normal display name") == "normal display name"
    assert csv_formula_safe_cell(None) == ""
