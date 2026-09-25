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


def validate_password_reset_options(
    options: PasswordResetOptions,
    *,
    target_count: int,
    manual_password: str = "",
) -> None:
    if options.mode is PasswordResetMode.PASSPHRASE:
        raise ValueError("Passphrase mode is not available in this release.")
    if options.mode is PasswordResetMode.MANUAL:
        if target_count != 1:
            raise ValueError("Manual password mode requires exactly one eligible target.")
        if len(manual_password) < 8:
            raise ValueError("Manual passwords must contain at least 8 characters.")
        return
    if options.mode is PasswordResetMode.STRONG:
        if options.length < 12 or options.length > 64:
            raise ValueError("Password length must be between 12 and 64.")
        selected = sum(
            (
                options.include_uppercase,
                options.include_lowercase,
                options.include_numbers,
                options.include_symbols,
            )
        )
        if selected < 2:
            raise ValueError("Select at least two character categories.")


def format_password_reset_preview_summary(options: PasswordResetOptions) -> str:
    lines = [
        "Password mode: "
        + {
            PasswordResetMode.STRONG: "Strong generated",
            PasswordResetMode.PASSPHRASE: "Passphrase",
            PasswordResetMode.MANUAL: "Manual",
        }[options.mode],
        "Change at next sign-in: Required",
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
        lines.append("Unique per user: Yes")
    elif options.mode is PasswordResetMode.PASSPHRASE:
        lines.insert(1, f"Words: {options.passphrase_word_count}")
        lines.append("Unique per user: Yes")
    return "\n".join(lines)
