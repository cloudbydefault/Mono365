"""Deterministic, UI-independent in-session target basket."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from mono365.targets.models import TargetIdentity


SelectionListener = Callable[[tuple[TargetIdentity, ...]], None]


class TargetSelectionStore:
    """Ordered target set shared across views for the application session."""

    def __init__(self) -> None:
        self._targets: dict[tuple[object, str], TargetIdentity] = {}
        self._listeners: list[SelectionListener] = []

    @property
    def count(self) -> int:
        return len(self._targets)

    def snapshot(self) -> tuple[TargetIdentity, ...]:
        return tuple(self._targets.values())

    def add(self, target: TargetIdentity) -> bool:
        key = target.selection_key
        if key in self._targets:
            return False
        self._targets[key] = target
        self._notify()
        return True

    def add_many(self, targets: Iterable[TargetIdentity]) -> int:
        added = 0
        for target in targets:
            key = target.selection_key
            if key not in self._targets:
                self._targets[key] = target
                added += 1
        if added:
            self._notify()
        return added

    def remove(self, target: TargetIdentity) -> bool:
        removed = self._targets.pop(target.selection_key, None)
        if removed is None:
            return False
        self._notify()
        return True

    def remove_key(self, target: TargetIdentity) -> bool:
        return self.remove(target)

    def clear(self) -> None:
        if self._targets:
            self._targets.clear()
            self._notify()

    def subscribe(self, listener: SelectionListener) -> Callable[[], None]:
        self._listeners.append(listener)
        listener(self.snapshot())

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _notify(self) -> None:
        current = self.snapshot()
        for listener in tuple(self._listeners):
            listener(current)
