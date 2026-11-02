# Delete users — recoverable Entra deletion

**Branch:** `feature/identity-delete-users` · Draft PR [#59](https://github.com/cloudbydefault/Mono365/pull/59)  
**Reference commit:** `2346354` (simplified soft-delete workflow)

## What it does

**Delete users** moves selected accounts into **Microsoft Entra → Users → Deleted users** (recoverable soft delete). Mono365 does not permanently purge deleted items and does not run offboarding or other mutations before delete.

### End-to-end workflow

1. **Select users** on the Identity screen (same bulk target selection as other identity actions).
2. **Live resolution** — targets resolve to Microsoft Graph object IDs; display names and UPNs are shown in Action Center.
3. **Action Center preview** — tenant, operator, target count, and per-user state before you continue.
4. **Typed confirmation** — destructive dialog; Execute stays disabled until the exact token matches.
5. **`DELETE /v1.0/users/{id}`** — one request per confirmed, eligible target (HTTP **204** only).
6. **Per-user result** — Action Center and audit show outcome for each user (success, failure, blocked, or uncertain).

## Required Microsoft Graph permissions

Delete users needs only these **delegated** scopes (plus baseline sign-in):

| Scope | Purpose |
|--------|---------|
| `User.Read.All` | Resolve and refresh users for preview and execution |
| `User.ReadWrite.All` | Soft delete via `DELETE /users/{id}` |

Mono365’s default deployment app registration lists **23 unique delegated permissions** (Teams optional scopes excluded). Admin consent must include the two scopes above for delete to be available in Action Center.

Sign-in still works with fewer permissions; missing delete scopes block the action with the missing scope names shown in Action Center.

## Mono365 safety checks (before DELETE)

Mono365 blocks DELETE locally for:

| Check | Why |
|--------|-----|
| **Self-deletion** | Will not delete the signed-in operator account |
| **On-premises synced users** | `onPremisesSyncEnabled` accounts are blocked in Mono365 (use your directory sync process) |
| **Tenant mismatch** | Action plan tenant must match the deployment session |
| **Identity drift** | Object ID or UPN changed since preview — re-preview and confirm |
| **Missing permissions** | `User.ReadWrite.All` / `User.Read.All` not granted on the session |

Mono365 does **not** pre-scan directory roles, PIM, or group memberships. **Microsoft Graph enforces administrator and other authorization rules** at delete time. If Graph refuses deletion (for example a privileged administrator), the user receives **HTTP 403** (or another Graph error) and Action Center shows that **per-user failure message**. Mono365 does not request `Directory.AccessAsUser.All`.

Blocked or failed targets never send DELETE; there is **no automatic retry** after an ambiguous DELETE response.

## Confirmation

- Scrollable confirmation with destructive styling; operator and tenant in the copy.
- Target list: display name, UPN, object ID, Member/Guest, eligibility.
- Typed token (case-sensitive): `DELETE 1 USER` or `DELETE N USERS`.
- Copy explains recoverable deletion (~30-day restore window) and **Entra admin center → Users → Deleted users**.

## Outcomes after DELETE

| Result | Meaning |
|--------|---------|
| **Succeeded / verified** | HTTP 204; follow-up GET on active users returns 404 |
| **Succeeded / acknowledged** | HTTP 204; user still visible on immediate GET, or verification read failed — confirm in Entra |
| **Failed** | Graph error (including **403** authorization), unexpected status, or 404 on DELETE |
| **Uncertain** | Network or timeout on DELETE with no definitive response — **do not auto-retry**; verify in Entra |
| **Blocked** | Mono365 guard or execution-time revalidation (self, sync, identity drift, etc.) |

Recovery guidance is attached to successful deletes where applicable. Audit uses the existing action audit store (no secrets). The identity catalog refreshes after a completed delete operation.

## UAT (controlled test tenant only)

Use a dedicated test tenant and disposable accounts. **Do not run against production without approval.**

### Single user

- [ ] Deployment sign-in with `User.Read.All` and `User.ReadWrite.All` consented.
- [ ] Identity → **Delete users** → one resolved user → Action Center preview shows name, UPN, object ID.
- [ ] Wrong typed token keeps Execute disabled; **Cancel** performs zero Graph mutations.
- [ ] Correct `DELETE 1 USER` → execute → per-user result; user appears under **Deleted users** in Entra (when Graph allows delete).
- [ ] Activity / audit shows the operation without secrets.

### Bulk (2–3 users)

- [ ] Preview shows correct **target count** and each row.
- [ ] Token must be `DELETE N USERS` matching the count.
- [ ] Mixed results: eligible users delete; blocked users (self, synced) show block reason and **no DELETE**; Graph **403** on an admin shows Graph’s message for that user only.
- [ ] Results table distinguishes verified vs acknowledged vs failed vs uncertain; recovery text visible where applicable.

### Regression checks

- [ ] Cross-tenant session blocks the plan.
- [ ] Re-running Execute on a finished plan is prevented.
- [ ] Identity list refreshes after completion.

## Tests (automated)

Mocked tests only — **no live Graph DELETE** in CI:

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest tests/test_delete_users.py -q
QT_QPA_PLATFORM=offscreen python3 -m pytest -q
python3 -m compileall mono365 tests
python3 -m pip check
```

Coverage includes single and bulk flows, confirmation cancel, HTTP 204 and 403, partial bulk failure, ambiguous network on DELETE, permission and self-delete preflight.

## Key code (orientation)

| Path | Role |
|------|------|
| `mono365/actions/user_delete_policy.py` | Self, sync, operator checks |
| `mono365/actions/user_delete_execution.py` | Live refresh and identity match before DELETE |
| `mono365/actions/operations_delete_users.py` | DELETE executor and post-204 verification |
| `mono365/actions/user_delete_preview.py` | Confirmation copy and typed token |
| `mono365/actions/engine.py` | Preflight, preview, execute |
| `mono365/graph/mutation.py` | Bounded `delete_user()` |

**Status:** Draft PR — do not merge until review and test-tenant UAT are complete.
