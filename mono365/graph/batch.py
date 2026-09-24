"""Deterministic batch live validation for the current target basket."""

from __future__ import annotations

from collections.abc import Iterable

from mono365.graph.models import LiveTargetResolution
from mono365.graph.resolver import LiveTargetResolver
from mono365.targets.models import TargetIdentity


class BatchTargetValidator:
    def __init__(
        self,
        resolver: LiveTargetResolver,
    ) -> None:
        self._resolver = resolver

    def validate(
        self,
        targets: Iterable[TargetIdentity],
    ) -> tuple[LiveTargetResolution, ...]:
        return tuple(self._resolver.resolve(target) for target in targets)
