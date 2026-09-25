"""Cryptographic password generation for reset actions."""

from __future__ import annotations

import secrets
import string

from mono365.actions.passphrase_wordlist import eff_wordlist
from mono365.actions.password_reset_config import (
    ALLOWED_PASSPHRASE_SEPARATORS,
    PasswordResetMode,
    PasswordResetOptions,
)

_SYMBOLS = "!@#$%^&*()-_=+[]{}?"
_UPPER = string.ascii_uppercase
_LOWER = string.ascii_lowercase
_DIGITS = string.digits


class PasswordGeneratorError(ValueError):
    """Invalid generator configuration."""


def generate_strong_password(options: PasswordResetOptions) -> str:
    if options.mode is not PasswordResetMode.STRONG:
        raise PasswordGeneratorError("Strong generator requires STRONG mode.")
    length = options.length
    if length < 12 or length > 64:
        raise PasswordGeneratorError("Password length must be between 12 and 64.")
    pools: list[str] = []
    required: list[str] = []
    if options.include_uppercase:
        pools.append(_UPPER)
        required.append(secrets.choice(_UPPER))
    if options.include_lowercase:
        pools.append(_LOWER)
        required.append(secrets.choice(_LOWER))
    if options.include_numbers:
        pools.append(_DIGITS)
        required.append(secrets.choice(_DIGITS))
    if options.include_symbols:
        pools.append(_SYMBOLS)
        required.append(secrets.choice(_SYMBOLS))
    if len(pools) < 2:
        raise PasswordGeneratorError(
            "Select at least two character categories for strong passwords."
        )
    alphabet = "".join(pools)
    remaining = length - len(required)
    if remaining < 0:
        raise PasswordGeneratorError("Length is too short for selected categories.")
    chars = required + [secrets.choice(alphabet) for _ in range(remaining)]
    rng = secrets.SystemRandom()
    rng.shuffle(chars)
    return "".join(chars)


def generate_passphrase(options: PasswordResetOptions) -> str:
    if options.mode is not PasswordResetMode.PASSPHRASE:
        raise PasswordGeneratorError("Passphrase generator requires PASSPHRASE mode.")
    separator = options.passphrase_separator
    if separator not in ALLOWED_PASSPHRASE_SEPARATORS:
        raise PasswordGeneratorError("Passphrase separator is not allowed.")
    count = options.passphrase_word_count
    if count < 5 or count > 8:
        raise PasswordGeneratorError("Passphrase word count must be between 5 and 8.")
    words = eff_wordlist()
    selected = [secrets.choice(words) for _ in range(count)]
    body = separator.join(selected)
    if options.passphrase_numeric_suffix_enabled:
        digits = options.passphrase_numeric_suffix_digits
        if digits < 2 or digits > 4:
            raise PasswordGeneratorError("Numeric suffix must be between 2 and 4 digits.")
        suffix = "".join(str(secrets.choice(range(10))) for _ in range(digits))
        return f"{body}{separator}{suffix}"
    return body


def generate_passwords_for_targets(
    options: PasswordResetOptions,
    *,
    target_count: int,
    manual_password: str | None = None,
) -> list[str]:
    if target_count < 1:
        return []
    if options.mode is PasswordResetMode.MANUAL:
        if target_count != 1 or not manual_password:
            raise PasswordGeneratorError(
                "Manual password mode requires exactly one target and a password."
            )
        return [manual_password]
    passwords: list[str] = []
    for _ in range(target_count):
        if options.mode is PasswordResetMode.PASSPHRASE:
            passwords.append(generate_passphrase(options))
        else:
            passwords.append(generate_strong_password(options))
    return passwords
