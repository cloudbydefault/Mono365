# Teams TAP early message cleanup (PR #67)

## Goal

After a successful **Revoke Temporary Access Pass** action, an operator may optionally **soft-delete the associated Teams chat message** before the scheduled expiration cleanup runs. TAP revocation and Teams deletion remain independent: Teams failure never rolls back a successful revoke.

## Record schema (`tap_slots`)

New cleanup records (scheduled when Mono365 shares TAPs via Teams) include non-secret **`tap_slots`**:

| Field | Purpose |
| --- | --- |
| `user_object_id` | Entra object ID for each account represented in the message |
| `authentication_method_id` | Graph TAP method ID when creation returned it |
| `method_created_at` | Graph `createdDateTime` when available (detect replacement) |

TAP **secret values are never stored**. Integrity HMACs include a canonical digest of `tap_slots`; records with empty `tap_slots` still verify using the legacy digest (backward compatible).

## Eligibility

Early cleanup is allowed only when **every** slot in the record is provably unusable:

- Method present with `isUsable == false`, or expired by timestamp, or
- Exact method ID missing **and** no replacement TAP on that user, or
- Same method ID with matching creation metadata when Graph still returns it

Blocked when:

- Any represented TAP is still usable
- Multi-TAP message: one account still has a valid TAP
- Slot lacks `authentication_method_id` (legacy association)
- Graph state is unknown (permissions, network, multiple methods)
- Method missing but a **different** TAP exists (replacement)
- Cleanup record already **completed**
- Tenant / sender does not match the signed-in operator session

Scheduled expiration cleanup is unchanged and remains the fallback.

## Operator workflow

1. Revoke TAP (existing PR #66 flow).
2. If cleanup records are associated via `tap_slots`, **Remove associated Teams message…** appears.
3. When several messages match, pick the exact cleanup **record ID** (message/chat binding) in a selection dialog.
4. Review dialog shows record ID, destination chat ID, sender object ID, message ID, TAP count, eligibility, and retention disclaimer.
5. Confirm performs a bound soft-delete: the same integrity-verified record is reloaded immediately before Graph deletion; session generation and capabilities are rechecked.

## Security notes (PR #67 review)

- Contradictory Graph GET/LIST TAP reads fail closed unless LIST data proves the recorded method is unusable with matching identity metadata.
- Early delete never targets the first matching record by default when multiple exist.
- Scheduled cleanup runner and manual early cleanup share atomic store claims under the cleanup file lock; Graph DELETE runs only after a successful claim and never while the lock is held.
- A successful claim sets status **`in_progress`** with an **`active_claim_token`**; another worker cannot claim the same record until the owner finalizes or orphan reconciliation marks it **uncertain** (stale in-progress claims are not blindly retried—Graph may already have accepted DELETE).
- Legacy cleanup HMAC uses the original ten-field canonical string; records with `tap_slots` use an eleventh digest segment. When `active_claim_token` and `claim_started_at` are present, verification accepts **only** the digest that includes both claim fields (slotted in-progress records cannot verify with a slots-only signature). Empty-slot records without claim metadata verify against both legacy formats.
- Early delete re-resolves the live Graph session, generation, operator, tenant, and auth after the last eligibility evaluation and immediately before Teams soft-delete.

Mono365 does **not** promise exactly-once Teams deletion across process crashes when Graph cannot participate in a local atomic transaction; uncertain outcomes require scheduled fallback or operator review.

## Soft-delete vs retention

Teams **soft-delete** hides the message in chat; it is **not** guaranteed permanent erasure from Microsoft 365 retention, litigation hold, or eDiscovery exports.

## Manual / synthetic test path

1. Share a TAP via Teams (creates cleanup record with `tap_slots` when Graph returns method IDs).
2. Revoke that TAP from **Tools → Revoke Temporary Access Pass**.
3. Choose **Remove associated Teams message…**, confirm eligibility in the review dialog, and soft-delete.
4. Verify legacy records (no `tap_slots`) still expire on schedule only—early action stays unavailable.

## Limitations / product decisions

- Cleanup records created **before** this feature cannot be tied to a revoked method ID; early cleanup is unavailable by design.
- If Graph create TAP does not return an method ID, slots may lack `authentication_method_id` and block early cleanup.
- Multiple concurrent TAP methods for one user block safe automatic inference everywhere (revoke and early cleanup).
