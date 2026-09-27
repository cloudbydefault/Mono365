"""Assisted live-user matching for unresolved manual action targets."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum

from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.models import LiveUser

MIN_MEANINGFUL_QUERY_LENGTH = 3
MAX_SUGGESTIONS = 5


class MatchStrength(str, Enum):
    STRONG = "strong"
    POSSIBLE = "possible"


@dataclass(frozen=True, slots=True)
class AssistedUserCandidate:
    object_id: str
    display_name: str | None
    user_principal_name: str | None
    mail: str | None
    account_enabled: bool | None
    user_type: str | None
    score: float
    strength: MatchStrength
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AssistedResolutionResult:
    """Ranked suggestions for one assisted-resolution search."""

    original_input_token: str
    search_text: str
    candidates: tuple[AssistedUserCandidate, ...]


_PUNCTUATION = re.compile(r"[^\w\s]+", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


def normalize_identity_text(value: str | None) -> str:
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = _PUNCTUATION.sub(" ", text)
    text = _WHITESPACE.sub(" ", text.strip())
    return text.casefold()


def normalize_address_local_part(value: str | None) -> str:
    if not value:
        return ""
    local = value.split("@", 1)[0]
    return normalize_identity_text(local)


def tokenize(value: str) -> tuple[str, ...]:
    normalized = normalize_identity_text(value)
    if not normalized:
        return ()
    return tuple(part for part in normalized.split(" ") if part)


def meaningful_query_length(value: str) -> int:
    return len(re.sub(r"\s+", "", normalize_identity_text(value)))


def derive_search_anchors(query: str) -> tuple[str, ...]:
    if meaningful_query_length(query) < MIN_MEANINGFUL_QUERY_LENGTH:
        return ()
    tokens = tokenize(query)
    if not tokens:
        return ()
    anchors: list[str] = []
    first = tokens[0]
    if len(first) >= MIN_MEANINGFUL_QUERY_LENGTH:
        anchors.append(first)
    if len(tokens) > 1:
        last = tokens[-1]
        if len(last) >= MIN_MEANINGFUL_QUERY_LENGTH and last not in anchors:
            anchors.append(last)
    return tuple(anchors)


def rank_assisted_candidates(
    search_text: str,
    users: tuple[LiveUser, ...],
    *,
    original_input_token: str,
    limit: int = MAX_SUGGESTIONS,
) -> AssistedResolutionResult:
    scored: list[AssistedUserCandidate] = []
    for user in users:
        candidate = _score_user(search_text, user)
        if candidate is not None:
            scored.append(candidate)
    scored.sort(
        key=lambda item: (
            -item.score,
            normalize_identity_text(item.display_name),
            normalize_identity_text(item.user_principal_name),
            item.object_id.casefold(),
        )
    )
    return AssistedResolutionResult(
        original_input_token=original_input_token,
        search_text=search_text,
        candidates=tuple(scored[:limit]),
    )


def build_assisted_action_target(live: LiveUser, input_token: str) -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        origin=ActionTargetOrigin.ASSISTED_LIVE,
        live_user=live,
        input_token=input_token,
    )


def _score_user(input_token: str, user: LiveUser) -> AssistedUserCandidate | None:
    query_norm = normalize_identity_text(input_token)
    if not query_norm:
        return None
    display = normalize_identity_text(user.display_name)
    upn = normalize_identity_text(user.user_principal_name)
    mail = normalize_identity_text(user.mail)
    upn_local = normalize_address_local_part(user.user_principal_name)
    mail_local = normalize_address_local_part(user.mail)

    reasons: list[str] = []
    score = 0.0

    if (
        query_norm == display
        or query_norm == upn
        or query_norm == mail
        or (upn_local and query_norm == upn_local)
        or (mail_local and query_norm == mail_local)
    ):
        score += 100.0
        reasons.append("exact normalized match")

    query_tokens = tokenize(input_token)
    display_tokens = tokenize(user.display_name or "")
    if query_tokens and display_tokens and query_tokens == display_tokens:
        score += 40.0
        reasons.append("full name token match")

    if len(query_tokens) >= 1 and len(display_tokens) >= 1:
        if display_tokens[0].startswith(query_tokens[0]) or query_tokens[0].startswith(
            display_tokens[0]
        ):
            score += 18.0
            reasons.append("first-name prefix")
    if len(query_tokens) >= 2 and len(display_tokens) >= 2:
        if display_tokens[-1].startswith(query_tokens[-1]) or query_tokens[-1].startswith(
            display_tokens[-1]
        ):
            score += 18.0
            reasons.append("surname prefix")

    if upn_local and query_tokens:
        joined = "".join(query_tokens)
        if upn_local.startswith(joined) or joined in upn_local:
            score += 14.0
            reasons.append("UPN similarity")
        else:
            ratio = SequenceMatcher(None, joined, upn_local).ratio()
            if ratio >= 0.55:
                score += ratio * 10.0
                reasons.append("UPN similarity")

    if mail_local and query_tokens:
        joined = "".join(query_tokens)
        if mail_local.startswith(joined) or joined in mail_local:
            score += 14.0
            reasons.append("mail local-part similarity")
        else:
            ratio = SequenceMatcher(None, joined, mail_local).ratio()
            if ratio >= 0.55:
                score += ratio * 10.0
                reasons.append("mail local-part similarity")

    if score < 12.0:
        return None

    strong_signals = sum(
        1
        for marker in (
            "first-name prefix",
            "surname prefix",
            "UPN similarity",
            "full name token match",
            "exact normalized match",
        )
        if marker in reasons
    )
    strength = (
        MatchStrength.STRONG
        if strong_signals >= 2 or "exact normalized match" in reasons
        else MatchStrength.POSSIBLE
    )
    return AssistedUserCandidate(
        object_id=user.id,
        display_name=user.display_name,
        user_principal_name=user.user_principal_name,
        mail=user.mail,
        account_enabled=user.account_enabled,
        user_type=user.user_type,
        score=score,
        strength=strength,
        reasons=tuple(reasons),
    )
