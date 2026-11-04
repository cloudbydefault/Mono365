# Hybrid Adaptive Card + native Copy (PR #65 experiment)

One Microsoft Graph `chatMessage` combines:

1. **Adaptive Card attachment** — full Mono365 TAP panel (🔐 header, emphasis containers, full-width Account and UPN rows, validity columns, footer). Credential **values are not** in the card JSON; a subtle line directs operators to the native code block below.
2. **Native Graph HTML `<codeblock>`** — exact `SYNTH-CARD-TEST-*` with Teams **Copy** (credential appears **once** in the payload).

## Settings test

**Settings → Teams integration test** → verify 1:1 destination → **Send synthetic hybrid card + Copy test…**

Default prototype order: **Adaptive Card first**, credential HTML **after** the `<attachment>` placeholder (`HybridCodeblockPlacement.AFTER_ATTACHMENT`). Unit tests also build `BEFORE_ATTACHMENT` for ordering experiments.

## What to verify in Teams

| Client | Check |
|--------|--------|
| **Desktop** | Dark card panel matches production Adaptive Card styling; code block below (or above if testing alternate build) shows Copy; Copy copies full synthetic value |
| **Web** | Same ordering and Copy if supported |
| **Mobile** | Layout may stack; Copy not guaranteed |

If the card and code block render far apart or out of order, note client and ordering — that is a Teams rendering limitation, not a Mono365 send regression.

## Production paths (unchanged)

- **Standard message** — default share format
- **Rich Adaptive Card** — credential inside card (select-to-copy)
- **Native Graph HTML** — HTML-only layout experiment

Hybrid is **synthetic Settings test only** until product approval.

## Code

| Module | Role |
|--------|------|
| `mono365/teams/tap_hybrid_message.py` | Build hybrid bodies, placement, secret-once validation |
| `mono365/teams/tap_card.py` | `EXTERNAL_NATIVE_CODEBLOCK` shell |
| `mono365/teams/tap_sharing.py` | `send_synthetic_tap_hybrid_card_copy_test_message()` |
| `tests/test_teams_tap_hybrid_message.py` | Structure, placement, send path |

## If hybrid fails in your tenant

Do **not** treat plain HTML mimicry as the goal. Report:

- Whether the Adaptive Card renders
- Whether the code block renders in the same message
- Relative order (card vs Copy block)
- Whether Copy still works

Closest fallback remains **separate messages** (card-only test vs native Copy test) or future product decision — not HTML-only replacement of the card.
