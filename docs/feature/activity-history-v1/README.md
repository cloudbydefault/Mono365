# Activity History v1

Mono365 **Activity** is a **read-only viewer** for the local append-only JSONL audit log (`activity_audit.jsonl` under the app config directory). It is **not** Microsoft 365 unified audit or tenant-wide auditing.

## Screenshot

Place a capture of the Activity screen in this folder as `activity-history-v1.png` (dark theme, filters + tree visible) when validating a release.

## Audit coverage (current)

**Persisted rows** are only created in `ActionAuditStore.append_execution`, which is called from `ActionFlowController._finalize_execution` after `ActionEngine.execute` completes (`mono365/ui/action_state.py`). Any workflow **not** executed through that path leaves **no** row in `activity_audit.jsonl` until additional instrumentation is added.

Rough inventory:

| Area | Routed through `ActionFlowController` | Typically has JSONL rows when execution finishes |
| --- | --- | --- |
| Action Center — catalog actions (password reset, TAP create, offboarding, group/access package work, Intune/Autopilot, Exchange studios when using the flow, etc.) | Yes | Yes, unless append failed (user sees audit warning) |
| Standalone **Tools** controllers (e.g. TAP revoke assisted flow, UPN/device resolve, compare tools) | No | No — **gap** |
| Teams TAP share / cleanup scheduling / settings panels | No | No — **gap** |
| Other dialogs that call Graph without going through `ActionFlowController` | No | No — **gap** |

**Examples of known gaps** (no implied audit row today): assisted **TAP revocation**, **Teams TAP** share/cleanup flows, and similar tool-only mutating paths. Verify with a local JSONL file after an operation; do not infer coverage from UI labels alone.

## Follow-up scope

- Define a small **audit hook** API (or reuse `ActionAuditStore` with a narrowed DTO) callable from standalone controllers after successful Graph mutations.
- Cover TAP revoke, Teams TAP share/cleanup, and other high-impact standalone flows with **non-secret** fields only.
- Optionally unify “operation id” semantics across flows for clearer grouping in Activity.

## Limitations (v1)

- **Tail window:** Reads use a bounded number of bytes from the end of the JSONL file (see `_MAX_TAIL_READ` in `views/activity.py`). **Load more** extends the in-memory newest-first list by scanning more of the tail in larger chunks; rows older than the furthest scan may remain unreachable until the scan grows.
- **Search:** With a non-empty search box, Mono365 scans the **growing tail window** asynchronously (same algorithm as paging: bounded `max_bytes_from_end` with chunk doubling until the whole file is covered or limits hit). Matches use **one shared case-folded substring check** across every string field on `AuditRecord` (UI filters and disk hits use the same logic). Up to 500 hits are merged with the loaded buffer. A banner shows roughly how many megabytes of the file were scanned; that is **not** a guaranteed full-file search if you stop early.
- **Filtering:** Action / outcome / tenant / operator values in the filter drop-downs are derived from the **merged** search buffer + loaded rows. Date filters require a parseable `completed_at` (ISO date prefix); rows with invalid dates are **excluded** when a date range is active.
- **Grouping** is by `operation_id` only; unrelated rows sharing an ID would group together (unexpected in normal use).
- **Export** writes UTF-8 CSV of the **current filtered** rows. Cells that could be interpreted as spreadsheet formulas (`=`, `+`, `-`, `@` after leading whitespace) are prefixed with `'` at export time only — the JSONL file is unchanged.
- **Malformed lines** are skipped when reading; the file is never truncated or overwritten by the viewer.
- **Secrets:** TAP passwords, reset passwords, and tokens are **not** written to JSONL; `input_token` remains a resolver token, not a credential.

## Data safety

- Viewer does **not** retry Graph operations or mutate tenant state.
- Read/write errors while loading are handled without claiming successful persistence.
