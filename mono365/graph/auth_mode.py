"""Graph authentication mode and session provenance."""

from __future__ import annotations

from enum import Enum


class GraphAuthMode(str, Enum):
    """How Mono365 obtains Microsoft Graph access for this process."""

    DEPLOYMENT = "deployment"
    POWERSHELL_TEST = "powershell_test"


class AuthProvider(str, Enum):
    """Non-secret provenance for an established Graph session."""

    DEPLOYMENT = "deployment"
    POWERSHELL_TEST = "powershell_test"


def allows_production_actions(provider: AuthProvider) -> bool:
    return provider is AuthProvider.DEPLOYMENT
