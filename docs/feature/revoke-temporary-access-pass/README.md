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
2. Enter UPN → **Verify user and load TAP**.
3. Review metadata (status, created, validity, one-time, usability, method ID).
4. **Revoke TAP…** → explicit confirmation naming user + method.
5. Mono365 re-fetches the method; if it changed, revoke aborts.
6. Graph DELETE runs only against the verified method ID.

Credential values are never displayed, persisted, or logged. If Graph ever returns `temporaryAccessPass` on read, parsing fails closed.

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
| `tests/test_tap_revocation.py` | Graph mocks + safety tests |
