# Mono365 — Teams TAP sharing — Checkpoint D

Branch: `feature/teams-tap-card` (draft PR → `feature/teams-tap-sharing`)

## Scope

- **Rich Adaptive Card** Teams message format for TAP sharing (Adaptive Card schema **1.2**).
- Up to **10** TAPs in a **single** Graph `chatMessage` with one attachment ID (`Mono365TapShareCard001`).
- **Standard message** path unchanged (Checkpoint B verified plain-text format).
- Share dialog **format selector** (default: Standard message).
- **Synthetic Adaptive Card test** — fixed synthetic TAP only; no real transmission opt-in; no cleanup scheduling. Available from **Settings → Teams integration test** (verified 1:1 test user) and Share via Teams.
- Checkpoint **C** cleanup unchanged: one message ID, same soft-delete schedule.

## Graph payload

- `body.contentType`: `html`
- `body.content`: `<attachment id="Mono365TapShareCard001"></attachment>`
- `attachments[]`: `contentType` `application/vnd.microsoft.card.adaptive`, serialized card JSON
- Delegated **ChatMessage.Send** only; no bot.

## Safety (Checkpoint B preserved)

- Format chosen **before** send; confirmation shows selected format.
- **No automatic fallback POST** after card errors, timeouts, ambiguous delivery, or malformed HTTP 201.
- Payload size validated **before** POST; oversized bundles fail without splitting.
- No credential persistence or logging of TAP values.

## Local UAT sequence

1. Run synthetic Adaptive Card test from **Settings → Teams integration test** (verify one-to-one test user UPN) or Share via Teams.
2. Confirm rendering in Teams web/desktop.
3. Optionally send real TAPs using **Rich card** with transmission opt-in (organizational approval required).

Do **not** change production authorization, merge to `main`, or publish RC3 from this checkpoint.

## Screenshots (synthetic TAPs)

```bash
PYTHONPATH=. QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_tap_share_dialog.py
```

Output:

- `docs/feature/teams-tap-sharing-checkpoint-b/` — legacy filenames (dialog baseline)
- `docs/feature/teams-tap-sharing-checkpoint-d/` — Checkpoint D (format selector + synthetic test control)

## Adaptive Card mockup (not Teams rendering proof)

`docs/feature/teams-tap-sharing-checkpoint-d/adaptive-card-mockup.json` — JSON built from synthetic credentials for local inspection only.

Synthetic card confirmation screenshot:

```bash
PYTHONPATH=. QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_card_test_confirm_dialog.py
```

Output: `docs/feature/teams-tap-sharing-checkpoint-d/teams-card-test-confirm-dialog-560x320*.png`

## Tests

`tests/test_teams_tap_adaptive_card.py` — schema, Graph body, pairing, escaping, size limits, synthetic mode, no double POST, cleanup compatibility.
