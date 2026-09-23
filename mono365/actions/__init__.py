"""Typed foundations for future operational actions."""

from mono365.actions.models import ActionDefinition, RiskLevel
from mono365.actions.registry import ActionRegistry

__all__ = ["ActionDefinition", "ActionRegistry", "RiskLevel"]
