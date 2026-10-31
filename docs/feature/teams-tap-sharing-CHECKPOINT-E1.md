# Checkpoint E.1 — Simplify Share via Teams UI

**Branch:** `feature/teams-tap-sharing` · **PR #56** (Draft)

## Summary

- Compact intro and authorization readiness (full policy text under **Technical details** when sharing is disabled).
- Post-send **success receipt** (`Message accepted · HTTP 201 · …`) with format and recipient; no read-receipt implication.
- **Cleanup** one-line local schedule; UTC, attempts, and retention notes in expandable **Technical details**.
- After successful send: credential preview hidden (secrets still scrubbed); synthetic Adaptive Card test removed from this dialog (Settings only).
- Scrollable body with fixed verify/send and Close footer.

## Screenshots (synthetic TAPs)

| File | State |
|------|--------|
| `teams-tap-sharing-checkpoint-e1/teams-tap-share-ready-*.png` | Verified, ready to send |
| `teams-tap-sharing-checkpoint-e1/teams-tap-share-sent-*.png` | After HTTP 201 (preview hidden) |
| `teams-tap-sharing-checkpoint-e1/teams-tap-share-auth-disabled-720x560.png` | Local opt-in off |

Regenerate: `QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_tap_share_dialog.py`

## Unchanged (by design)

Graph send payloads, authorization gates, tenant binding, verification, TAP validation, no-auto-retry, scrubbing, cleanup scheduling/retries. Standard message remains the default format.
