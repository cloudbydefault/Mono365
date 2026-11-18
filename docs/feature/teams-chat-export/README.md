# Teams Chat Export — Milestone A (backend)

Native Python backend aligned with `Export-TeamsChats-Mono365-v2.ps1` semantics:

- App-only `GET /users/{id}/chats/getAllMessages`
- Conservative `lastModifiedDateTime` lower bound on Graph; exact `createdDateTime` filtering locally (no upper modified bound)
- Outputs: `messages.raw.json`, `messages.csv`, `chat-index.csv`, `index.html`, `summary.json`, per-chat HTML, orphan transcript
- Staging folder lifecycle with complete / cancelled / failed markers

Milestone A.1 hardens pagination (user-scoped `nextLink`, redirect refusal), fidelity (full CSV bodies, HTML→plaintext, sender/channel/deleted metadata, chat index observed senders), staging cleanup (`_jsonl` never in completed exports), and finalization (renamed export folders).

POSIX staging directories use owner-only permissions where supported; Windows ACL tightening is documented only (no elevation in A.1).

Milestone B (planned): Settings UI + app-only credential entry.  
Milestone C (planned): Assisted user resolution + live user picker (TAP Management pattern) with tenant binding between delegated resolution and app-only export.

## Package layout

`mono365/teams/export/`

| Module | Role |
|--------|------|
| `models.py` | Request/result, `VerifiedExportUser`, formats |
| `date_range.py` | Frozen windows, presets, custom dates |
| `pagination.py` | Trusted `nextLink` validation |
| `graph_client.py` | Graph paging, retries, token refresh |
| `normalize.py` | Message normalization |
| `orchestrator.py` | End-to-end export |
| `writers/` | JSON, CSV, HTML, summary |