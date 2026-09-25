"""Offline EFF large wordlist for passphrase generation."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources

_MIN_WORD_COUNT = 2000


@lru_cache(maxsize=1)
def eff_wordlist() -> tuple[str, ...]:
    package = "mono365.data"
    name = "eff_large_wordlist.txt"
    with resources.files(package).joinpath(name).open(encoding="utf-8") as handle:
        words: list[str] = []
        for line in handle:
            parts = line.strip().split()
            if len(parts) >= 2:
                words.append(parts[1].casefold())
    if len(words) < _MIN_WORD_COUNT:
        raise RuntimeError("Passphrase word list does not meet minimum size requirements.")
    return tuple(words)


def wordlist_size() -> int:
    return len(eff_wordlist())
