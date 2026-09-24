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

    def put(self, resolution: LiveTargetResolution) -> bool:
        return self.put_many((resolution,))

    def put_many(self, resolutions: Iterable[LiveTargetResolution]) -> bool:
        batch = tuple(resolutions)
        if not batch:
            return False
        tenants = {
            resolution.tenant_id.casefold()
            for resolution in batch
            if resolution.tenant_id
        }
        if len(tenants) > 1:
            return False
        tenant = next(iter(tenants)) if tenants else None
        if (
            self._tenant_id is not None
            and tenant is not None
            and tenant != self._tenant_id
        ):
            return False
        if self._tenant_id is None and tenant is not None:
            self._tenant_id = tenant
        for resolution in batch:
            self._results[resolution.target.selection_key] = resolution
        self._notify()
        return True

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
