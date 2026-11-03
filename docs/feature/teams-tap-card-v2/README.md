# Teams TAP Adaptive Card v2

Modernized Mono365 Temporary Access Pass Adaptive Card (schema **1.5**) for verified one-to-one Teams sharing. Real sends still use the existing authorization, confirmation, Graph posting, cleanup, and bundle limits — only the card payload layout changed.

## Before vs after

| Aspect | Previous (1.2) | Modernized (1.5) |
|--------|----------------|------------------|
| Schema | 1.2 | 1.5 |
| Layout | Flat `TextBlock` / `FactSet` stack | Bordered `Container` per account |
| Account grouping | Separator spacing between users | One emphasis container per TAP |
| UPN / validity | Repeated `FactSet` rows | Compact `ColumnSet` under each account |
| Header | Emoji + “MONO365 · SECURE ONBOARDING” | **Mono365** title + **Temporary Access Pass** subtitle |
| Credential area | Accent monospace `TextBlock` | Read-only **`Input.Text`** (production default) |
| Card actions | None | Still **none** (no submit / URL actions on TAP cards) |

Production messages and the **synthetic Adaptive Card test** in Teams integration settings both use the same default card builder: read-only **`Input.Text`** with the TAP prefilled in a field-like control, plus subtle copy guidance. There is **no** copy icon and **no** card actions.

## Why read-only `Input.Text` for production

Mono365 posts Adaptive Cards through **Microsoft Graph** as static attachments (`application/vnd.microsoft.card.adaptive`). That path does not support:

- `Action.CopyToClipboard` or any other native one-click copy control
- Custom HTML, JavaScript, or clipboard APIs inside the card
- Interactive handlers unless a separate **bot / messaging extension / action service** receives `Action.Submit` or invoke payloads (which we deliberately avoid so TAP values are never posted back through card actions)

Read-only **`Input.Text`** (`isReadOnly`: true, `value` set to the exact TAP) was chosen because it:

- Presents the secret in a **field-like** control that users can focus and copy from on desktop, web, and mobile more consistently than monospace `TextBlock` alone
- Keeps the card **action-free** — no `Action.Submit`, no `Action.OpenUrl`, no risk of credential leakage via card action payloads
- Preserves **exact TAP strings** (no trimming or reformatting)

Users still copy manually (select field contents → copy). Mono365 does **not** claim a one-click copy button in Teams for Graph-posted cards.

## Copy UX study (synthetic JSON exports)

Three variants remain exported under this folder for side-by-side Teams review (`scripts/export_teams_tap_card_v2_variants.py`). All use synthetic `SYNTH-CARD-TEST-*` values.

| Variant | Element | Role |
|---------|---------|------|
| A | `CodeBlock` / `PlainText` | Desktop/web CodeBlock experiment; poor mobile support |
| B | `Input.Text` read-only | **Same as production** |
| C | `TextBlock` monospace | Fallback compatibility reference |

See variant notes below for client-specific copy behavior.

### A — `CodeBlock` (`language`: `PlainText`)

- **Teams desktop/web:** CodeBlock UI (read-only). Not supported on Teams mobile.
- **Copy:** No supported clipboard action; manual selection has been reported as unreliable in some Teams builds ([teams.ts#234](https://github.com/microsoft/teams.ts/issues/234)).

### B — `Input.Text` (production)

- **Copy:** Focus the field and copy its contents. No submit actions on the card.
- **Note:** Some clients may still render the control like an editable box even when read-only.

### C — `TextBlock` monospace (reference)

- Plain text selection; kept for comparison only.

## Revoke / “Remove TAP” (not in the card)

Mono365 **does not** add a “Remove TAP” or revoke button on the Teams card in this release.

- **Today:** Operators can rely on existing **Mono365-side** flows (message cleanup scheduling after expiration, operational discipline in Teams) and future **in-app revoke** UX — not embedded in the static Adaptive Card.
- **Future in-app idea:** A Mono365 Settings or share-history action such as “Revoke shared pass” that records operator intent locally and guides follow-up (e.g. delete Teams message via Graph where permitted, invalidate the pass in Entra). That stays in the desktop app, not inside the card body.
- **Why not revoke on the card:** A button on the card would require **`Action.Submit` or `Action.Execute`** handled by a registered bot or messaging service that receives the TAP context. Mono365’s current architecture sends **one-way Graph chat messages** without an action backend. Adding revoke-on-card would imply new interactive infrastructure, security review, and tenant registration — out of scope for this card refresh.

## Compatibility notes

- **Graph attachment shape** unchanged (`application/vnd.microsoft.card.adaptive`, same attachment id).
- **Payload size** and **10 TAP** bundle cap unchanged.
- **Exact TAP strings** preserved; whitespace-padded secrets still rejected at build time.

## Artifacts

| File | Purpose |
|------|---------|
| `adaptive-card-v2-production.json` | Default card for real shares and synthetic tests |
| `variant_a_codeblock_plaintext.json` | Copy study A |
| `variant_b_input_text_readonly.json` | Copy study B (matches production) |
| `variant_c_textblock_monospace.json` | Copy study C |

Regenerate:

```bash
python3 scripts/export_teams_tap_card_v2_variants.py
```

Do not send real TAPs when validating rendering; use the built-in synthetic Adaptive Card test in Teams integration settings.
