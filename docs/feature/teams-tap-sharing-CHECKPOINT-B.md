# Mono365 — Teams TAP sharing — Checkpoint B

Branch: `feature/teams-tap-sharing`

## Scope

- **Share via Teams** on `CredentialCreatedDialog` when successful TAP credentials are present (deployment Graph sign-in).
- Verified **one-to-one coworker** destination (exact UPN, authoritative membership).
- Preview with masked TAPs, expiration, one-time-use; explicit confirmation before send.
- **Fail-closed production gate:** real TAP transmission requires `MONO365_TEAMS_TAP_SHARING_APPROVED=1` (environment only — not a Settings toggle).
- Checkpoint A dummy test under Settings unchanged.
- No automatic message deletion (Checkpoint C).

## Security

- TAP values are not written to audit, settings, logs, or persistent queues.
- Message body is built from in-memory `EphemeralCredential` instances only.
- Credential dialog scrubbing on close is unchanged.

## Screenshots (synthetic data)

`PYTHONPATH=. QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_tap_share_dialog.py`

Output: `docs/feature/teams-tap-sharing-checkpoint-b/`

## Authorized UAT send

After organizational approval only:

```bash
export MONO365_TEAMS_TAP_SHARING_APPROVED=1
```

Do not enable for production until security sign-off.
