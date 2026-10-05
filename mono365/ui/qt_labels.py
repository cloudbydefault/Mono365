"""Qt label helpers for visible control text."""


def escape_ampersand_for_button(label: str) -> str:
    """Return QPushButton text where literal ampersands are escaped for Qt."""

    return label.replace("&", "&&")
