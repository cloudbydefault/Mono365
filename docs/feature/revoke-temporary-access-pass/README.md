# Revoke Temporary Access Pass

Operators can revoke an Entra user's **Temporary Access Pass authentication method** through Microsoft Graph without viewing or storing the credential value.

## Graph API

| Operation | Path |
|-----------|------|
| List methods | `GET /users/{id}/authentication/temporaryAccessPassMethods` |
| Revalidate | `GET /users/{id}/authentication/temporaryAccessPassMethods/{methodId}` |
| Revoke | `DELETE /users/{id}/authentication/temporaryAccessPassMethods/{methodId}` |

**Permission:** existing `UserAuthMethod-TAP.ReadWrite.All` (`GraphCapability.USER_TAP_READWRITE`). No new scopes.

**Role:** Entra administrator privileges are required in the tenant (same expectation as TAP creation).

## UI workflow

**Tools → Revoke Temporary Access Pass** (also **Identity → Revoke Temporary Access Pass**, command palette `tools.revoke_tap`):

1. Connect to Microsoft Graph with TAP ReadWrite granted.
2. Enter a UPN, email, display name, partial name, or object ID.
3. Optional: **Search live users…** → review ranked candidates → **Use selected user** (re-fetches the account by object ID from Graph).
4. **Verify user and load TAP** — exact identifiers use the shared `resolve_manual_users` fast path (then re-fetch by object ID); prepared users load TAP metadata only after Graph revalidation.
5. Review metadata (status, created, validity, one-time, usability, method ID).
6. **Revoke TAP…** → explicit confirmation naming user + method.
7. Mono365 re-fetches the method; if it changed, revoke aborts.
8. Graph DELETE runs only against the verified method ID.

Assisted search never auto-selects a candidate for revoke. Changing the search field or Graph session clears prepared users and TAP verification state.

Credential values are never displayed, persisted, or logged. If Graph ever returns `temporaryAccessPass` on read, parsing fails closed.

## Safety controls (PR #66 review)

- **Stale UPN:** Editing the UPN field clears verified user, TAP metadata, session binding, and the revoke action until **Verify user and load TAP** succeeds again. Revoke is refused if the visible UPN does not match the verified identity.
- **Session binding:** Each successful verification records tenant ID, operator object ID, Graph session generation, and verified UPN. Sign-out, tenant change, operator change, or session replacement clears the selection. DELETE re-checks binding immediately before mutation (including after async revalidation).
- **Operator identity:** Revoke requires a signed-in operator with a valid Entra object ID; missing operator identity does not bypass policy checks.
- **DELETE outcomes:** HTTP **204** is treated as success. Other **2xx** responses are verified independently (method still present → uncertain; gone → revoked). No blind retries on ambiguous network responses.
- **Graph TAP reads:** `temporaryAccessPass: null` on GET/LIST is accepted per Microsoft Graph v1.0; only non-null secret values fail closed.
- **Malformed Graph reads:** Unexpected TAP method payloads surface explicit errors instead of “No TAP found.”
- **Confirmation UI:** User and method metadata use plain-text labels (no RichText HTML injection from directory data).

## Teams integration (separate)

Revoking a TAP **does not** delete Teams chat messages that may contain the pass.

Checkpoint C **TAP message cleanup** (`mono365/teams/tap_cleanup_schedule.py`) schedules deletion after **TAP expiration** when the operator opted in at send time. A future enhancement could register an **early cleanup** pass when an operator revokes a TAP (same store, new trigger), but that is intentionally **not** wired today to keep revoke and Teams deletion independent.

## Code map

| Module | Role |
|--------|------|
| `mono365/graph/tap_methods.py` | Read/list/parse TAP methods (metadata only) |
| `mono365/actions/tap_revocation.py` | Inspect + revoke with revalidation |
| `mono365/graph/mutation.py` | `delete_temporary_access_pass_method()` |
| `mono365/ui/views/tap_revoke.py` | Themed Tools UI |
| `tests/test_tap_revocation.py` | Graph mocks + revoke/delete outcome tests |
| `tests/test_tap_revoke_ui.py` | Stale input, assisted list, and policy UI tests |
| `tests/test_tap_revoke_controller.py` | Session binding before async DELETE |
| `tests/test_tap_revoke_assisted.py` | Resolve/search/confirm controller tests |
