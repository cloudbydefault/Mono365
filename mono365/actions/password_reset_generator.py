"""Cryptographic password generation for reset actions."""

from __future__ import annotations

import secrets
import string

from mono365.actions.password_reset_config import PasswordResetMode, PasswordResetOptions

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
        passwords.append(generate_strong_password(options))
    return passwords
