# Hybrid Adaptive Card + native Copy

One Microsoft Graph `chatMessage` combines:

1. **Adaptive Card attachment** — approved Mono365 TAP panel (🔐 header, emphasis containers, full-width Account and UPN rows, validity columns, footer). Credential **values are not** in the card JSON.
2. **Native Graph HTML `<codeblock>`** — each TAP appears **once** with Teams **Copy**.

## Production sharing

In the TAP share dialog, choose **Hybrid card + native Copy (Adaptive Card + code block)** (combo index **3**). Default format remains **Standard message** (index 0).

Uses the same authorization, verified 1:1 destination, confirmation (format label shown), delivery uncertainty handling, and cleanup as other Teams TAP sends.

## Settings synthetic tests

| Button | Purpose |
|--------|---------|
| Send synthetic hybrid card + Copy test… | One account (`SYNTH-CARD-TEST-0001`) |
| Send synthetic hybrid two-account test… | Pairing (`0001` + `0002`, two Copy blocks) |

Also available: Adaptive Card-only, native HTML-only tests.

## Payload rules (enforced in code)

- Each TAP secret exactly **once** in the full Graph JSON (native code block only).
- Adaptive Card attachment JSON must **not** contain TAP values.
- Exactly **one** native code block per TAP.

## Code

| Module | Role |
|--------|------|
| `mono365/teams/tap_hybrid_message.py` | Hybrid body builder + validation |
| `mono365/teams/tap_presentation.py` | `HYBRID_ADAPTIVE_CARD_COPY` |
| `mono365/teams/tap_sharing.py` | Production + synthetic send |
| `tests/test_teams_tap_hybrid_message.py` | Payload, pairing, authorization |
