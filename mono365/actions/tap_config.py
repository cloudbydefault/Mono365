"""Non-secret Temporary Access Pass configuration for the active action flow."""

from __future__ import annotations

from dataclasses import dataclass

_DEFAULT_LIFETIME_MINUTES = 60
_MIN_LIFETIME_MINUTES = 10
_MAX_LIFETIME_MINUTES = 43200


@dataclass(frozen=True, slots=True)
class TapOptions:
    lifetime_minutes: int = _DEFAULT_LIFETIME_MINUTES
    is_usable_once: bool = True
    copy_to_clipboard: bool = False


def default_tap_options() -> TapOptions:
    return TapOptions()


def validate_tap_options(options: TapOptions) -> None:
    if options.lifetime_minutes < _MIN_LIFETIME_MINUTES:
        raise ValueError(
            f"Temporary Access Pass lifetime must be at least {_MIN_LIFETIME_MINUTES} minutes."
        )
    if options.lifetime_minutes > _MAX_LIFETIME_MINUTES:
        raise ValueError(
            f"Temporary Access Pass lifetime cannot exceed {_MAX_LIFETIME_MINUTES} minutes."
        )


def format_tap_preview_summary(options: TapOptions) -> str:
    return "\n".join(
        (
            f"Lifetime: {options.lifetime_minutes} minutes",
            f"One-time use: {'Yes' if options.is_usable_once else 'No'}",
            f"Copy after creation: {'Yes' if options.copy_to_clipboard else 'No'}",
        )
    )
