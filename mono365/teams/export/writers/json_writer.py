"""Streaming JSON writers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class StreamingRawJsonArrayWriter:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._file = path.open("w", encoding="utf-8")
        self._file.write("[\n")
        self._first = True
        self._count = 0

    @property
    def count(self) -> int:
        return self._count

    def write_object(self, obj: dict[str, Any]) -> None:
        if not self._first:
            self._file.write(",\n")
        self._first = False
        json.dump(obj, self._file, ensure_ascii=False)
        self._count += 1

    def flush(self) -> None:
        self._file.flush()

    def close(self) -> None:
        if self._file.closed:
            return
        self._file.write("\n]\n")
        self._file.close()


class ChatJsonlWriter:
    """Append normalized payloads per chat without holding all messages in RAM."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("a", encoding="utf-8")
        self.count = 0

    @property
    def path(self) -> Path:
        return self._path

    def write(self, obj: dict[str, Any]) -> None:
        json.dump(obj, self._file, ensure_ascii=False)
        self._file.write("\n")
        self.count += 1

    def flush(self) -> None:
        self._file.flush()

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()