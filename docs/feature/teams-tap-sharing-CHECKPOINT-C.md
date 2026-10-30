# Checkpoint C — Teams TAP message expiration cleanup

Optional, best-effort soft-delete of Teams messages that contained TAPs after the latest TAP expiration time.

## Behavior

- Scheduling is opt-in via **Attempt to remove this Teams message after TAP expiration** (default off).
- Cleanup records are created only after Microsoft Graph confirms send with HTTP 201 and a message ID.
- Mono365 runs cleanup while the desktop app is connected; overdue records reconcile on reconnect.
- Requires delegated `Chat.ReadWrite` (optional; not part of default deployment sign-in).

## Screenshots

Synthetic PyQt6 captures live under `teams-tap-sharing-checkpoint-c/`.

Generate:

```bash
python scripts/capture_teams_tap_cleanup_status.py
```

## Tests

```bash
pytest tests/test_teams_tap_cleanup.py tests/test_teams_tap_share_ui.py -q
```
