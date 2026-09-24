"""Session-only live resolution results keyed by tenant and target."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from mono365.graph.models import LiveTargetResolution
from mono365.targets.models import TargetIdentity


ResolutionListener = Callable[[tuple[LiveTargetResolution, ...]], None]


class LiveResolutionStore:
    def __init__(self) -> None:
        self._tenant_id: str | None = None
        self._results: dict[tuple[object, str], LiveTargetResolution] = {}
        self._listeners: list[ResolutionListener] = []

    @property
    def tenant_id(self) -> str | None:
        return self._tenant_id

    def set_tenant(self, tenant_id: str | None) -> None:
        normalized = tenant_id.casefold() if tenant_id else None
        if normalized != self._tenant_id:
            self._tenant_id = normalized
            self.clear()

    def put(self, resolution: LiveTargetResolution) -> None:
        tenant = resolution.tenant_id.casefold() if resolution.tenant_id else None
        if tenant != self._tenant_id:
            self._tenant_id = tenant
            self._results.clear()
        self._results[resolution.target.selection_key] = resolution
        self._notify()

    def put_many(self, resolutions: Iterable[LiveTargetResolution]) -> None:
        changed = False
        for resolution in resolutions:
            tenant = (
                resolution.tenant_id.casefold()
                if resolution.tenant_id
                else self._tenant_id
            )
            if self._tenant_id is not None and tenant != self._tenant_id:
                self._results.clear()
            self._tenant_id = tenant
            self._results[resolution.target.selection_key] = resolution
            changed = True
        if changed:
            self._notify()

    def get(self, target: TargetIdentity) -> LiveTargetResolution | None:
        return self._results.get(target.selection_key)

    def snapshot(self) -> tuple[LiveTargetResolution, ...]:
        return tuple(self._results.values())

    def clear(self) -> None:
        if self._results:
            self._results.clear()
            self._notify()

    def subscribe(self, listener: ResolutionListener) -> Callable[[], None]:
        self._listeners.append(listener)
        listener(self.snapshot())

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _notify(self) -> None:
        snapshot = self.snapshot()
        for listener in tuple(self._listeners):
            listener(snapshot)
