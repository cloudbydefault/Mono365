"""Graph authentication mode and session provenance."""

from __future__ import annotations

from enum import Enum


class GraphAuthMode(str, Enum):
    """How Mono365 obtains Microsoft Graph tokens for this process."""

    DEPLOYMENT = "deployment"
    DEVELOPMENT = "development"


class AuthProvider(str, Enum):
    """Non-secret provenance for an established Graph session."""

    DEPLOYMENT = "deployment"
    DEVELOPMENT = "development"


def allows_production_actions(provider: AuthProvider) -> bool:
    return provider is AuthProvider.DEPLOYMENT
