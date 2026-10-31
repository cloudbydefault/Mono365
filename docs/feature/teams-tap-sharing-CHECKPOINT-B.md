# Mono365 — Teams TAP sharing — Checkpoint B

Branch: `feature/teams-tap-sharing`

## Scope

- **Share via Teams** on `CredentialCreatedDialog` when successful TAP credentials are present (deployment Graph sign-in).
- Verified **one-to-one coworker** destination (exact UPN, authoritative membership).
- Preview with masked TAPs, expiration, one-time-use; scrollable confirmation listing **every** recipient (not a truncated message preview).
- Explicit send states: Not verified → Ready → Sending → Sent / Failed / Delivery uncertain.
- After HTTP **201**, Send is disabled permanently for that bundle; success UI shows no credential values.
- **Fail-closed production gate:** real TAP transmission requires **both** `MONO365_TEAMS_TAP_SHARING_APPROVED=1` (local operator opt-in only) **and** `MONO365_TEAMS_TAP_SHARING_TENANT_ID` matching the signed-in Entra tenant. Matching these variables is workstation configuration only — not organizational security authorization.
- No `transmission_allowed` caller bypass on `send_tap_share_message`.
- Checkpoint A dummy test under Settings unchanged.
- No automatic message deletion (Checkpoint C).

## Security

- TAP values are not written to audit, settings, logs, or persistent queues.
- Message body is built from in-memory `EphemeralCredential` instances only; preview scrubs exact TAP cells after successful send and on dialog close.
- TAP expiration is computed from Graph `startDateTime` or `createdDateTime` plus `lifetimeInMinutes` at credential creation; Teams send rejects missing, naive, or expired TAPs.
- Session or tenant change during an in-flight send resolves to **Delivery uncertain** (never **Sent** under a new session).
- Stale discovery workers do not emit UI signals.
- Credential dialog scrubbing on close is unchanged.
- Mono365 does not claim immediate erasure of every secret from Python process memory.

## Screenshots (synthetic data)

`PYTHONPATH=. QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_tap_share_dialog.py`

Output: `docs/feature/teams-tap-sharing-checkpoint-b/` (`820×640` and `1050×700`).

## Local authorized testing only

After organizational security approval **and** explicit tenant binding for a non-production tenant:

```bash
export MONO365_TEAMS_TAP_SHARING_APPROVED=1
export MONO365_TEAMS_TAP_SHARING_TENANT_ID="<entra-tenant-id>"
```

Do not merge Checkpoint B for production TAP delivery until separately approved.
