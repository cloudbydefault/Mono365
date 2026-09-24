"""Read-only Microsoft Graph authentication and live validation."""

from mono365.graph.models import (
    GraphConfiguration,
    GraphConnectionState,
    LiveTargetResolution,
    ResolutionStatus,
)

__all__ = [
    "GraphConfiguration",
    "GraphConnectionState",
    "LiveTargetResolution",
    "ResolutionStatus",
]
