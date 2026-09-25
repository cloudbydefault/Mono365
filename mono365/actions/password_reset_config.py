"""Non-secret password reset configuration and ephemeral execution input."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class PasswordResetMode(str, Enum):
    STRONG = "strong"
    PASSPHRASE = "passphrase"
    MANUAL = "manual"


@dataclass(frozen=True, slots=True)
class PasswordResetOptions:
    mode: PasswordResetMode = PasswordResetMode.STRONG
    length: int = 14
    include_uppercase: bool = True
    include_lowercase: bool = True
    include_numbers: bool = True
    include_symbols: bool = True
    unique_per_user: bool = True
    passphrase_word_count: int = 6
    passphrase_separator: str = "-"


@dataclass(slots=True)
class PasswordResetExecutionInput:
    """Session-only holder; manual password must never be persisted."""

    options: PasswordResetOptions
    manual_password: str = field(default="", repr=False)

    def clear_secrets(self) -> None:
        self.manual_password = ""

    def __repr__(self) -> str:
        return (
            f"PasswordResetExecutionInput(mode={self.options.mode.value}, "
            f"manual_password=redacted)"
        )


def format_password_reset_preview_summary(options: PasswordResetOptions) -> str:
    lines = [
        "Password mode: "
        + {
            PasswordResetMode.STRONG: "Strong generated",
            PasswordResetMode.PASSPHRASE: "Passphrase",
            PasswordResetMode.MANUAL: "Manual",
        }[options.mode],
        "Change at next sign-in: Required",
        f"Unique per user: {'Yes' if options.unique_per_user else 'No'}",
    ]
    if options.mode is PasswordResetMode.STRONG:
        lines.insert(1, f"Length: {options.length}")
        categories = []
        if options.include_uppercase:
            categories.append("uppercase")
        if options.include_lowercase:
            categories.append("lowercase")
        if options.include_numbers:
            categories.append("numbers")
        if options.include_symbols:
            categories.append("symbols")
        if categories:
            lines.insert(2, f"Character classes: {', '.join(categories)}")
    elif options.mode is PasswordResetMode.PASSPHRASE:
        lines.insert(1, f"Words: {options.passphrase_word_count}")
    return "\n".join(lines)
