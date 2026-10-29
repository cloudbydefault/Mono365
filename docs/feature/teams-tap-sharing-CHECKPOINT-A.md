# Mono365 — Teams TAP sharing — Checkpoint A

Branch: `feature/teams-tap-sharing`

## Scope delivered (Checkpoint A only)

- Optional Teams Graph capabilities registered **outside** default `deployment_graph_scopes()`.
- Teams self-chat discovery with membership verification (no display-name inference).
- Harmless dummy test message via `POST /chats/{chat-id}/messages` (no TAP values).
- Settings entry: **Teams integration test…** (deployment sign-in required).
- PyQt6 dialog with explicit **Verify My Teams chat** and **Send test message** actions.

**Not implemented:** TAP sharing (Checkpoint B), message cleanup (Checkpoint C), coworker destination.

## Architecture

| Layer | Module |
|-------|--------|
| Capabilities | `mono365/graph/capabilities.py` — `OPTIONAL_TEAMS_*`, `optional_teams_graph_scopes()` |
| Destination model | `mono365/teams/destination.py` — extensible for future verified coworker 1:1 |
| Self-chat logic | `mono365/teams/self_chat.py` |
| Graph HTTP | `mono365/teams/messaging.py` — `TeamsGraphClient` |
| Orchestration | `mono365/teams/integration.py` |
| Qt async | `mono365/ui/teams_integration_state.py` |
| UI | `mono365/ui/teams_integration_test_dialog.py`, Settings + `main_window` wiring |

Existing TAP generation (`CredentialCreatedDialog`, `EphemeralCredential`, action engine) is **unchanged**.

## Permissions and consent

| Scope | Capability | Purpose | Default deployment registration |
|-------|------------|---------|--------------------------------|
| `ChatMessage.Send` | `teams_chat_message_send` | Send test / future TAP message | **No** — optional |
| `Chat.ReadBasic` | `teams_chat_read_basic` | List chats + members for verification | **No** — optional |
| `Chat.ReadWrite` | `teams_chat_readwrite` | Future soft-delete cleanup (Checkpoint C) | **No** — separate approval |

Administrators must add optional permissions to the Entra app registration and grant delegated consent. Deployment Assistant **configure permissions** continues to target `deployment_graph_scopes()` only — Teams scopes are **not** auto-merged into tenant-wide consent.

Runtime uses the existing delegated MSAL session via `acquire_access_token()` for the Teams capability set.

## Self-chat compatibility (Graph)

Mono365 does **not** assume the Teams client “chat with yourself” UI maps to a supported Graph chat.

Discovery algorithm:

1. `GET /me` with **`User.Read`** (`SIGN_IN` capability) — confirm operator object ID matches the signed-in session.
2. `GET /me/chats` (paginated; `@odata.nextLink` validated and rebuilt on `graph.microsoft.com` only).
3. For each `oneOnOne` candidate, **`GET /chats/{chat-id}/members`** (paginated) — authoritative membership.
4. Accept only when every member exposes **`userId`** (never opaque `conversationMember.id`) and all resolve to the operator.
5. Reject group chats, peer 1:1 chats, missing `userId`, ambiguous multiple matches, or incomplete membership pages.

Expanded `$expand=members` from chat list is **not** used for verification (Graph may return incomplete membership).

If no verified self-chat is found, the UI reports **unsupported/unavailable** and does **not** fall back to another chat, channel, or coworker.

Before every test send, Mono365 re-checks tenant, operator identity, and chat membership. Verified destinations are cleared when the Graph session generation changes.

Live validation against Microsoft 365 is required in your tenant (Checkpoint A manual step after merge).

## Security observations

- Checkpoint A sends a fixed non-secret test string only after explicit button clicks.
- No TAP/password values in logs, tests, screenshots, or persisted metadata.
- HTTP logging uses path-only safe logging consistent with `GraphClient`.
- Fail-closed: no send without verified destination; no auto-send after sign-in.

## Tests

- `tests/test_teams_self_chat.py`
- `tests/test_teams_checkpoint_a.py`

Run: `python3 -m pytest` (full suite), plus targeted Teams tests in `tests/test_teams_*.py`.

Latest run: **2033 passed**, 4 skipped (after Teams scope deployment exclusion fix).

## Screenshots

`PYTHONPATH=. QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_checkpoint_a_dialog.py`

Output: `docs/feature/teams-tap-sharing-checkpoint-a/`

## Known limitations

- Self-chat support varies by tenant/licensing; Graph may return zero qualifying chats.
- Additional Teams scopes may require interactive re-consent beyond the original Mono365 sign-in.
- HTTP 201 indicates Graph accepted the message, not that Teams displayed or the operator read it.
- PowerShell test sign-in cannot run Teams integration (deployment mode only).

## Next step

**Stop here.** Do not enable Checkpoint B (real TAP transmission) until organizational security review approves.
