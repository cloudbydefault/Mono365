# Teams Chat Export — Milestone A (backend)

Native Python backend aligned with `Export-TeamsChats-Mono365-v2.ps1` semantics:

- App-only `GET /users/{id}/chats/getAllMessages`
- Conservative `lastModifiedDateTime` lower bound on Graph; exact `createdDateTime` filtering locally (no upper modified bound)
- Outputs: `messages.raw.json`, `messages.csv`, `chat-index.csv`, `index.html`, `summary.json`, per-chat HTML, orphan transcript
- Staging folder lifecycle with complete / cancelled / failed markers

Milestone A.1 hardens pagination (user-scoped `nextLink`, redirect refusal), fidelity (full CSV bodies, HTML→plaintext, sender/channel/deleted metadata, chat index observed senders), staging cleanup (`_jsonl` never in completed exports), and finalization (renamed export folders).

POSIX staging directories use owner-only permissions where supported; Windows ACL tightening is documented only (no elevation in A.1).

Milestone B.1 hardens dedicated-app enforcement, fail-closed `live_authorization`, MSAL lifecycle, async deployment prepare/execute, pagination/staging safety, and regression tests.

Milestone B: optional Teams Chat Export in Advanced Deployment Setup — dedicated app client ID (non-secret persistence), bootstrap inspect for `Chat.Read.All` application permission and admin consent, explicit configure/consent review, masked client-secret auth test (no message retrieval), MSAL client-credentials provider, tenant/session authorization binding.  
Milestone C: Tools → Export Teams Chats workflow — assisted user resolution, frozen UTC window at review, explicit authorization grant, async export with progress/cancel, results UI, and metadata-only Activity History events.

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
| `auth/` | Client credentials + auth probe (no getAllMessages) |
| `deployment_service.py` | Teams export readiness via Deployment Assistant |
| `authorization.py` | Export consent binding / invalidation |
| `writers/` | JSON, CSV, HTML, summary |