"""Bulk assisted suggestion discovery and apply for Resolve UPNs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from threading import Lock

from mono365.actions.assisted_resolution import (
    AssistedResolutionResult,
    AssistedUserCandidate,
    MatchStrength,
    normalize_identity_text,
    rank_assisted_candidates,
)
from mono365.graph.models import LiveUser
from mono365.graph.users import GraphUsers
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    apply_assisted_live_user,
    set_row_message,
)

MAX_BULK_ASSISTED_WORKERS = 4
BULK_SUGGESTION_SCORE_MARGIN = 10.0


@dataclass(frozen=True, slots=True)
class UpnBulkSuggestion:
    batch_id: str
    row_id: str
    original_input: str
    top_object_id: str | None
    display_name: str | None
    user_principal_name: str | None
    user_type: str | None
    account_enabled: bool | None
    match_strength: MatchStrength | None
    score: float | None
    reasons: tuple[str, ...]
    second_best_score: float | None
    recommended_for_bulk_apply: bool
    search_error: str | None
    alternative_display_name: str | None = None
    alternative_strength: MatchStrength | None = None


@dataclass(frozen=True, slots=True)
class UpnBulkSuggestionBatch:
    batch_id: str
    tenant_id: str
    graph_generation: int
    suggestions: tuple[UpnBulkSuggestion, ...]


@dataclass(frozen=True, slots=True)
class UpnBulkApplyOutcome:
    batch: UpnResolutionBatch
    applied_row_ids: frozenset[str]
    failed_messages: dict[str, str]


def recommended_for_bulk_apply(
    top: AssistedUserCandidate,
    second_best_score: float | None,
) -> bool:
    if top.strength is not MatchStrength.STRONG:
        return False
    if second_best_score is None:
        return True
    return top.score - second_best_score >= BULK_SUGGESTION_SCORE_MARGIN


def suggestion_from_ranked(
    *,
    batch_id: str,
    row_id: str,
    original_input: str,
    ranked: AssistedResolutionResult,
) -> UpnBulkSuggestion:
    if not ranked.candidates:
        return _empty_suggestion(
            batch_id=batch_id,
            row_id=row_id,
            original_input=original_input,
        )
    top = ranked.candidates[0]
    second_score = ranked.candidates[1].score if len(ranked.candidates) > 1 else None
    alt_name = None
    alt_strength = None
    if len(ranked.candidates) > 1:
        alt_name = ranked.candidates[1].display_name
        alt_strength = ranked.candidates[1].strength
    recommend = recommended_for_bulk_apply(top, second_score)
    notes_reasons = tuple(top.reasons)
    return UpnBulkSuggestion(
        batch_id=batch_id,
        row_id=row_id,
        original_input=original_input,
        top_object_id=top.object_id,
        display_name=top.display_name,
        user_principal_name=top.user_principal_name,
        user_type=top.user_type,
        account_enabled=top.account_enabled,
        match_strength=top.strength,
        score=top.score,
        reasons=notes_reasons,
        second_best_score=second_score,
        recommended_for_bulk_apply=recommend,
        search_error=None,
        alternative_display_name=alt_name,
        alternative_strength=alt_strength,
    )


def suggestion_from_search_error(
    *,
    batch_id: str,
    row_id: str,
    original_input: str,
    message: str,
) -> UpnBulkSuggestion:
    return UpnBulkSuggestion(
        batch_id=batch_id,
        row_id=row_id,
        original_input=original_input,
        top_object_id=None,
        display_name=None,
        user_principal_name=None,
        user_type=None,
        account_enabled=None,
        match_strength=None,
        score=None,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=False,
        search_error=message,
    )


def lookup_assisted_suggestion(
    users: GraphUsers,
    *,
    batch_id: str,
    row_id: str,
    original_input: str,
    search_text: str | None = None,
) -> UpnBulkSuggestion:
    query = (search_text or original_input).strip()
    try:
        discovered = users.find_assisted_candidates(query)
        ranked = rank_assisted_candidates(
            query,
            discovered,
            original_input_token=original_input,
        )
        return suggestion_from_ranked(
            batch_id=batch_id,
            row_id=row_id,
            original_input=original_input,
            ranked=ranked,
        )
    except Exception as error:
        return suggestion_from_search_error(
            batch_id=batch_id,
            row_id=row_id,
            original_input=original_input,
            message="Suggestion lookup failed.",
        )


def discover_bulk_suggestions(
    batch: UpnResolutionBatch,
    search: Callable[[str, str], UpnBulkSuggestion],
    *,
    max_workers: int = MAX_BULK_ASSISTED_WORKERS,
    progress: Callable[[int, int], None] | None = None,
) -> UpnBulkSuggestionBatch:
    unresolved = tuple(
        row for row in batch.rows if row.status is UpnResolutionStatus.UNRESOLVED
    )
    total = len(unresolved)
    if total == 0:
        return UpnBulkSuggestionBatch(
            batch_id=batch.batch_id,
            tenant_id=batch.tenant_id,
            graph_generation=batch.graph_generation,
            suggestions=(),
        )
    groups: dict[str, list[tuple[int, UpnResolutionRow]]] = {}
    key_order: list[str] = []
    for index, row in enumerate(unresolved):
        key = normalize_identity_text(row.original_input)
        if key not in groups:
            groups[key] = []
            key_order.append(key)
        groups[key].append((index, row))

    results: list[UpnBulkSuggestion | None] = [None] * total
    completed = 0
    progress_lock = Lock()

    def work(normalized_key: str) -> None:
        nonlocal completed
        members = groups[normalized_key]
        representative = members[0][1]
        template = search(representative.row_id, representative.original_input)
        for index, row in members:
            results[index] = _rekey_suggestion(
                template,
                row.row_id,
                row.original_input,
            )
            with progress_lock:
                completed += 1
                if progress is not None:
                    progress(completed, total)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(work, key) for key in key_order]
        for future in as_completed(futures):
            future.result()

    ordered = tuple(s for s in results if s is not None)
    return UpnBulkSuggestionBatch(
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        graph_generation=batch.graph_generation,
        suggestions=ordered,
    )


def apply_bulk_suggestions(
    batch: UpnResolutionBatch,
    suggestions: UpnBulkSuggestionBatch,
    selected_row_ids: frozenset[str],
    fetch_live: Callable[[str], LiveUser],
    *,
    max_workers: int = MAX_BULK_ASSISTED_WORKERS,
    progress: Callable[[int, int], None] | None = None,
) -> UpnBulkApplyOutcome:
    by_row = {item.row_id: item for item in suggestions.suggestions}
    targets = [
        (row_id, by_row[row_id])
        for row_id in selected_row_ids
        if row_id in by_row and by_row[row_id].top_object_id
    ]
    total = len(targets)
    applied: set[str] = set()
    failed: dict[str, str] = {}
    current_batch = batch
    completed = 0
    batch_lock = Lock()

    def work(row_id: str, suggestion: UpnBulkSuggestion) -> tuple[str, str | None]:
        nonlocal current_batch
        try:
            live = fetch_live(suggestion.top_object_id or "")
            with batch_lock:
                current_batch = apply_assisted_live_user(current_batch, row_id, live)
            return row_id, None
        except ValueError as error:
            message = str(error)
            with batch_lock:
                current_batch = set_row_message(current_batch, row_id, message)
            return row_id, message
        except Exception:
            message = "Selected user is no longer available."
            with batch_lock:
                current_batch = set_row_message(current_batch, row_id, message)
            return row_id, message

    if not targets:
        return UpnBulkApplyOutcome(
            batch=current_batch,
            applied_row_ids=frozenset(),
            failed_messages={},
        )

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(work, row_id, suggestion): row_id
            for row_id, suggestion in targets
        }
        for future in as_completed(futures):
            row_id, message = future.result()
            completed += 1
            if message:
                failed[row_id] = message
            else:
                applied.add(row_id)
            if progress is not None:
                progress(completed, total)

    return UpnBulkApplyOutcome(
        batch=current_batch,
        applied_row_ids=frozenset(applied),
        failed_messages=failed,
    )


def suggestions_by_row_id(
    suggestion_batch: UpnBulkSuggestionBatch | None,
) -> dict[str, UpnBulkSuggestion]:
    if suggestion_batch is None:
        return {}
    return {item.row_id: item for item in suggestion_batch.suggestions}


def row_display_status(
    row: UpnResolutionRow,
    suggestion: UpnBulkSuggestion | None,
) -> str:
    if row.status is UpnResolutionStatus.EXACT:
        return "Exact"
    if row.status is UpnResolutionStatus.ASSISTED:
        return "Assisted"
    if row.status is UpnResolutionStatus.ERROR:
        return "Error"
    if suggestion is not None and suggestion.top_object_id and not suggestion.search_error:
        return "Suggested"
    return "Needs review"


def match_strength_label(strength: MatchStrength | None) -> str:
    if strength is MatchStrength.STRONG:
        return "Strong"
    if strength is MatchStrength.POSSIBLE:
        return "Possible"
    return "—"


def resolve_upn_table_notes(
    row: UpnResolutionRow,
    suggestion: UpnBulkSuggestion | None,
) -> str:
    if row.status is not UpnResolutionStatus.UNRESOLVED:
        return row.message or ""
    if suggestion is not None:
        if suggestion.search_error:
            return suggestion.search_error
        notes = suggestion_notes(suggestion)
        if notes:
            return notes
    return row.message or ""


def suggestion_notes(suggestion: UpnBulkSuggestion | None) -> str:
    if suggestion is None:
        return ""
    if suggestion.search_error:
        return suggestion.search_error
    if suggestion.top_object_id is None:
        return "No likely match."
    parts: list[str] = []
    if suggestion.reasons:
        parts.append(" · ".join(suggestion.reasons))
    if (
        suggestion.match_strength is MatchStrength.STRONG
        and suggestion.second_best_score is not None
        and not suggestion.recommended_for_bulk_apply
    ):
        parts.append("Strong suggestion, but another candidate scored similarly.")
    if suggestion.alternative_display_name:
        alt = match_strength_label(suggestion.alternative_strength)
        parts.append(f"Alternative: {suggestion.alternative_display_name} ({alt})")
    return " ".join(parts)


def summary_counts(
    rows: tuple[UpnResolutionRow, ...],
    suggestions: dict[str, UpnBulkSuggestion],
    *,
    selected_output_count: int,
) -> dict[str, int]:
    counts = {
        "exact": 0,
        "assisted": 0,
        "suggested": 0,
        "unresolved": 0,
        "error": 0,
        "selected": selected_output_count,
    }
    for row in rows:
        if row.status is UpnResolutionStatus.EXACT:
            counts["exact"] += 1
        elif row.status is UpnResolutionStatus.ASSISTED:
            counts["assisted"] += 1
        elif row.status is UpnResolutionStatus.ERROR:
            counts["error"] += 1
        elif row.row_id in suggestions and suggestions[row.row_id].top_object_id:
            if not suggestions[row.row_id].search_error:
                counts["suggested"] += 1
            else:
                counts["unresolved"] += 1
        else:
            counts["unresolved"] += 1
    return counts


def filter_rows_with_suggestions(
    rows: tuple[UpnResolutionRow, ...],
    filter_label: str,
    suggestions: dict[str, UpnBulkSuggestion],
) -> tuple[UpnResolutionRow, ...]:
    if filter_label == "Suggested":
        return tuple(
            row
            for row in rows
            if _row_is_suggested(row, suggestions)
        )
    if filter_label == "Needs review":
        return tuple(
            row
            for row in rows
            if row.status is UpnResolutionStatus.UNRESOLVED
            and not _row_is_suggested(row, suggestions)
        )
    from mono365.tools.upn_resolver import filter_rows

    return filter_rows(rows, filter_label)


def _row_is_suggested(
    row: UpnResolutionRow,
    suggestions: dict[str, UpnBulkSuggestion],
) -> bool:
    if row.status is not UpnResolutionStatus.UNRESOLVED:
        return False
    suggestion = suggestions.get(row.row_id)
    if suggestion is None:
        return False
    if suggestion.search_error:
        return False
    return bool(suggestion.top_object_id)


def row_is_suggestion_selectable(
    row: UpnResolutionRow,
    suggestions: dict[str, UpnBulkSuggestion],
) -> bool:
    return _row_is_suggested(row, suggestions)


def default_selected_suggestion_ids(
    suggestions: UpnBulkSuggestionBatch | None,
) -> frozenset[str]:
    if suggestions is None:
        return frozenset()
    return frozenset(
        item.row_id
        for item in suggestions.suggestions
        if item.recommended_for_bulk_apply and item.top_object_id
    )


def _empty_suggestion(
    *,
    batch_id: str,
    row_id: str,
    original_input: str,
) -> UpnBulkSuggestion:
    return UpnBulkSuggestion(
        batch_id=batch_id,
        row_id=row_id,
        original_input=original_input,
        top_object_id=None,
        display_name=None,
        user_principal_name=None,
        user_type=None,
        account_enabled=None,
        match_strength=None,
        score=None,
        reasons=(),
        second_best_score=None,
        recommended_for_bulk_apply=False,
        search_error=None,
    )


def _rekey_suggestion(
    template: UpnBulkSuggestion,
    row_id: str,
    original_input: str,
) -> UpnBulkSuggestion:
    if template.row_id == row_id and template.original_input == original_input:
        return template
    return replace(
        template,
        row_id=row_id,
        original_input=original_input,
    )
