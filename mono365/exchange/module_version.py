"""ExchangeOnlineManagement module version checks."""

from __future__ import annotations

_MINIMUM_MODULE_VERSION = (3, 0, 0)


def parse_module_version(value: str | None) -> tuple[int, int, int] | None:
    if not value:
        return None
    parts = value.strip().split(".")
    if len(parts) < 2:
        return None
    try:
        major = int(parts[0])
        minor = int(parts[1])
        patch = int(parts[2]) if len(parts) > 2 else 0
    except ValueError:
        return None
    return major, minor, patch


def module_version_supported(value: str | None) -> bool:
    parsed = parse_module_version(value)
    if parsed is None:
        return False
    return parsed >= _MINIMUM_MODULE_VERSION
