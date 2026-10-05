"""Safe Deployment Assistant failures."""

from __future__ import annotations


class DeploymentError(RuntimeError):
    """Operator-safe Deployment Assistant failure."""


class DeploymentBlockedError(DeploymentError):
    """Tenant mismatch or other hard stop before mutation."""


class DeploymentVerificationError(DeploymentError):
    """Graph acknowledged a write but readback did not confirm it."""
