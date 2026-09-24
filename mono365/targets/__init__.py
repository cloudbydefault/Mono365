"""Session target selection primitives."""

from mono365.targets.models import TargetIdentity, TargetType
from mono365.targets.selection import TargetSelectionStore

__all__ = ["TargetIdentity", "TargetSelectionStore", "TargetType"]
