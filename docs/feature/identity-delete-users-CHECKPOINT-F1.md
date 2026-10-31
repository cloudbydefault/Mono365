# Checkpoint F.1 — Delete users (recoverable Entra deletion)

**Branch:** `feature/identity-delete-users` · Draft PR to `main`

## Summary

- Enables **Delete users** on the Identity launcher; routes through Action Center like other production identity actions.
- Registers `identity.delete_users` with **RiskLevel.DESTRUCTIVE**, bulk support, and capabilities:
  - `User.ReadWrite.All` via distinct `GraphCapability.USER_DELETE`
  - `User.Read.All` / role read for live resolution and privileged-role protection
- Executes `DELETE /v1.0/users/{object-id}` only (HTTP **204**). No `/directory/deletedItems` permanent purge.
- Does **not** run offboarding, license cleanup, or other mutations before delete.

## Safety gates

| Gate | Behavior |
|------|----------|
| Live resolution | Refresh object ID and profile from Graph; reject missing, duplicate, or ID drift |
| Tenant / session | Plan tenant must match authenticated deployment session |
| Self-delete | Block signed-in operator |
| Synced users | Block `onPremisesSyncEnabled` |
| Privileged roles | Require `RoleManagement.Read.Directory`; block direct directory role assignments; fail closed if discovery incomplete |
| Execution TOCTOU | Re-run protection immediately before DELETE |

Blocked targets appear in preview with reasons; **no DELETE** is sent for blocked or revalidation-failed targets.

## Confirmation

Scrollable confirmation dialog (fixed footer), destructive styling, operator and tenant in copy, full target list (display name, UPN, object ID, Member/Guest, eligibility).

Typed token (case-sensitive): `DELETE N USERS` or `DELETE 1 USER`.

Explains recoverable deletion (~30-day restore window) and points to **Entra admin center → Users → Deleted users**.

## Execution outcomes

- **Succeeded / verified** — 204 and active-directory GET returns 404
- **Succeeded / acknowledged** — 204 but user still visible on immediate GET
- **Failed** — 403, 404 on DELETE, or unexpected status
- **Uncertain** — network/timeout on DELETE (no automatic DELETE retry) or ambiguous post-204 verification
- **Blocked** — policy or refresh failure at execution time

Audit records use existing `ActionAuditStore` (non-secret fields only). Identity catalog refresh runs after a completed delete operation.

## Key modules

| Path | Role |
|------|------|
| `mono365/actions/user_delete_policy.py` | Eligibility and privileged-role assessment |
| `mono365/actions/operations_delete_users.py` | Per-target DELETE executor and verification |
| `mono365/actions/user_delete_preview.py` | Confirmation copy and typed token |
| `mono365/graph/mutation.py` | Bounded `delete_user()` |
| `mono365/actions/engine.py` | Preflight refresh, preview, execute branch |

## Tests

Focused: `tests/test_delete_users.py` (mocks only — no live Graph deletes).

Run:

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest tests/test_delete_users.py -q
QT_QPA_PLATFORM=offscreen python3 -m pytest -q
python3 -m compileall mono365 tests
python3 -m pip check
```

## UAT checklist (controlled test tenant)

Use a dedicated test tenant and non-production accounts only.

- [ ] Sign in with deployment auth; grant includes `User.ReadWrite.All` and `RoleManagement.Read.Directory`.
- [ ] Identity → **Delete users** opens Action Center with selected targets.
- [ ] Preview shows tenant, operator, each target UPN/object ID, Member vs Guest.
- [ ] Blocked cases: self, synced user, Global Admin (or other directory role), unresolved UPN.
- [ ] Typed confirm wrong token keeps Execute disabled; cancel performs zero mutations.
- [ ] Single eligible test user: confirm `DELETE 1 USER`, execute; Graph 204; user in **Deleted users** in Entra portal.
- [ ] Bulk (2–3) test users: token `DELETE N USERS`; partial block shows blocked rows without DELETE.
- [ ] Action Center results distinguish verified vs accepted-only; recovery guidance visible.
- [ ] Activity / audit shows operation without secrets.
- [ ] Identity list refreshes after completion; repeat Execute on finished plan is prevented.

## F.1.1 safety review (PR #59)

- **Execution order:** live GET by confirmed object ID → object ID match → UPN match → full protection on fresh `LiveUser` → DELETE.
- **Privileged protection (fail closed):** direct directory roles, PIM eligibility schedules, role-assignable group memberships; incomplete Graph discovery blocks deletion.
- **Required delegated permissions (in addition to delete/read):** `RoleManagement.Read.Directory`, `RoleEligibilitySchedule.Read.Directory`, `GroupMember.Read.All`, `Group.Read.All` (v1.0 Graph only; no beta dependency).
- **Operator:** verified operator object ID required; empty/missing operator never disables self-protection.

Regression tests: `tests/test_delete_users_safety_f11.py`.

## F.1.2 final safety (PR #59)

- **Role-assignable groups:** block only when Graph returns `isAssignableToRole == true`; ordinary PROTECTED groups (dynamic, Exchange, on-premises) remain eligible after explicit per-group `isAssignableToRole` verification (unknown → fail closed).
- **PIM for Groups:** `GET /identityGovernance/privilegedAccess/group/eligibilityScheduleInstances` with **`PrivilegedEligibilitySchedule.Read.AzureADGroup`** (v1.0, read-only, paginated). Blocks PIM eligibility on role-assignable groups; permission/pagination failures fail closed.
- **Deployment:** Mono365 app registration now includes **24** unique delegated permissions; admin consent required for the new scope. Operators typically need an Entra role that can read PIM group schedules (for example Privileged Role Administrator).
- **Identity:** nonempty confirmed UPN and live UPN required before DELETE.

Tests: `tests/test_delete_users_safety_f12.py`.

**Do not merge** until re-review and controlled test-tenant UAT.

## F.1.3 verification and strict collections (PR #59)

- After HTTP **204**, verification GET **404** → Succeeded / Verified; user still in active directory → Succeeded / Acknowledged; verification read errors → Succeeded / Acknowledged (verification unavailable), not Uncertain.
- **Uncertain** remains only when DELETE itself lacks a definitive response (no auto-retry).
- Delete protection uses `strict_collection=True` via `mono365/graph/user_delete_discovery_read.py` (malformed or missing `value`, bad rows, bad nextLink → fail closed).

Tests: `tests/test_delete_users_safety_f13.py`.

## F.1.4 strict nextLink and verification parse guard (PR #59)

- Strict mode rejects present-but-invalid `@odata.nextLink` (null, empty, wrong type, bad URL, loops); absent property still means complete.
- Post-204 verification `ValueError` / `TypeError` → Succeeded / Acknowledged with parse-failure wording (never verified absent).

Tests: `tests/test_delete_users_safety_f14.py`.
