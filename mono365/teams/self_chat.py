"""Backward-compatible re-exports for Teams discovery types."""

from __future__ import annotations

from mono365.teams.discovery import (
    SelfChatDiscoveryResult,
    SelfChatDiscoveryStatus,
    TeamsDestinationDiscoveryResult,
    TeamsDestinationDiscoveryStatus,
    TeamsDiscoveryDiagnostic,
    discover_operator_self_chat,
    parse_chat_page,
    parse_member_page,
)
from mono365.teams.membership import (
    MemberVerificationResult,
    MemberVerificationStatus,
    is_one_on_one_chat,
    member_entra_user_id,
    verify_self_chat_members,
)

__all__ = [
    "MemberVerificationResult",
    "MemberVerificationStatus",
    "SelfChatDiscoveryResult",
    "SelfChatDiscoveryStatus",
    "TeamsDestinationDiscoveryResult",
    "TeamsDestinationDiscoveryStatus",
    "TeamsDiscoveryDiagnostic",
    "discover_operator_self_chat",
    "is_one_on_one_chat",
    "member_entra_user_id",
    "parse_chat_page",
    "parse_member_page",
    "verify_self_chat_members",
]
