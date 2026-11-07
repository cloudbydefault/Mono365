"""Locate PowerShell 7 (pwsh) without relying on a GUI-minimal PATH."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

_PWSH_NAME = "pwsh"
_WINDOWS_EXE = "pwsh.exe"


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _darwin_candidates() -> tuple[Path, ...]:
    return (Path("/opt/homebrew/bin/pwsh"), Path("/usr/local/bin/pwsh"))


def _windows_candidates() -> tuple[Path, ...]:
    candidates: list[Path] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env_name)
        if not root:
            continue
        candidates.append(Path(root) / "PowerShell" / "7" / _WINDOWS_EXE)
    candidates.append(Path(r"C:\Program Files\PowerShell\7") / _WINDOWS_EXE)
    candidates.append(Path(r"C:\Program Files (x86)\PowerShell\7") / _WINDOWS_EXE)
    seen: set[Path] = set()
    ordered: list[Path] = []
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        ordered.append(path)
    return tuple(ordered)


def _unix_candidates() -> tuple[Path, ...]:
    return (Path("/usr/local/bin/pwsh"), Path("/usr/bin/pwsh"))


def _extra_candidates() -> tuple[Path, ...]:
    system = platform.system()
    if system == "Darwin":
        return _darwin_candidates()
    if system == "Windows":
        return _windows_candidates()
    return _unix_candidates()


def resolve_pwsh_executable() -> str | None:
    """Return an absolute path to PowerShell 7, or ``None`` if not installed."""

    which_name = _WINDOWS_EXE if platform.system() == "Windows" else _PWSH_NAME
    on_path = shutil.which(which_name)
    if on_path:
        candidate = Path(on_path)
        if _is_executable_file(candidate):
            return str(candidate.resolve())

    for path in _extra_candidates():
        if _is_executable_file(path):
            return str(path.resolve())
    return None


def pwsh_missing_message() -> str:
    """Operator-facing text when Exchange requires PowerShell 7 but none was found."""

    base = "PowerShell 7 is required for Exchange Online."
    system = platform.system()
    if system == "Darwin":
        return (
            f"{base} Install from https://aka.ms/powershell or via Homebrew "
            "(brew install --cask powershell). Quit and reopen Mono365 after installing."
        )
    if system == "Windows":
        return (
            f"{base} Install from https://aka.ms/powershell or the Microsoft Store. "
            "Quit and reopen Mono365 after installing."
        )
    return (
        f"{base} Install from https://aka.ms/powershell. "
        "Quit and reopen Mono365 after installing."
    )
