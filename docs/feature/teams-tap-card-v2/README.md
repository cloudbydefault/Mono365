# Teams TAP Adaptive Card v2

Modernized Mono365 Temporary Access Pass Adaptive Card (schema **1.5**) for verified one-to-one Teams sharing. Real sends still use the existing authorization, confirmation, Graph posting, cleanup, and bundle limits — only the card payload layout changed.

## Before vs after

| Aspect | Previous (1.2) | Modernized (1.5) |
|--------|----------------|------------------|
| Schema | 1.2 | 1.5 |
| Layout | Flat `TextBlock` / `FactSet` stack | Bordered `Container` per account |
| Account grouping | Separator spacing between users | One emphasis container per TAP |
| UPN / validity | Repeated `FactSet` rows | Compact `ColumnSet` under each account |
| Header | Emoji + “MONO365 · SECURE ONBOARDING” | Title + subtle onboarding subtitle + pairing hint |
| Credential area | Accent monospace `TextBlock` | Configurable display mode (see below) |
| Card actions | None | Still **none** (no submit / URL actions on TAP cards) |

Production messages use **`TEXT_BLOCK`** credential rendering (variant C): monospace accent text plus “Select the pass above to copy.”

## Copy UX study (synthetic only)

Three variants are exported under this folder for side-by-side Teams review (`scripts/export_teams_tap_card_v2_variants.py`). All use synthetic `SYNTH-CARD-TEST-*` values.

### A — `CodeBlock` (`language`: `PlainText`)

- **Intent:** Teams 1.5 code-snippet presentation for a single-line TAP.
- **Teams desktop/web:** Renders in the CodeBlock UI (read-only). Microsoft documents CodeBlock for Teams web/desktop only.
- **Copy:** There is **no** supported `Action.CopyToClipboard` in Adaptive Cards. Teams CodeBlock copy-to-clipboard has been reported as unreliable or non-selectable in some builds ([teams.ts#234](https://github.com/microsoft/teams.ts/issues/234)). Do **not** promise one-click copy.
- **Mobile:** CodeBlock is **not** supported on Teams mobile; expect fallback or missing rendering.

### B — `Input.Text` (`isReadOnly`: true, value prefilled)

- **Intent:** Pre-filled field the user can focus and copy from.
- **Copy:** May improve selection in some clients; field can look editable even when read-only.
- **Risk:** Cards must **not** define `Action.Submit` (Mono365 omits all actions) so values are not posted back through card actions.

### C — `TextBlock` monospace (production default)

- **Intent:** Maximum client compatibility (desktop, web, mobile).
- **Copy:** Standard text selection; user copies only the TAP line. Hint text encourages selecting the pass, not the UPN block.

## What native Teams cards cannot do

- No official one-click **copy icon** without unsupported or non-native actions.
- No embedding TAPs in **URLs** or external hosting (not implemented; still forbidden).
- No **JavaScript**, custom HTML, or clipboard APIs inside the card.
- **CodeBlock** is not a mobile-safe choice for production TAP delivery.

## Compatibility notes

- **Graph attachment shape** unchanged (`application/vnd.microsoft.card.adaptive`, same attachment id).
- **Payload size** and **10 TAP** bundle cap unchanged.
- **Exact TAP strings** preserved (no trim/normalize); whitespace-padded secrets still rejected at build time.
- Prefer **variant C** for production until CodeBlock copy behavior is validated in your tenant’s Teams clients.

## Artifacts

| File | Purpose |
|------|---------|
| `adaptive-card-v2-production.json` | Default card sent with real shares |
| `variant_a_codeblock_plaintext.json` | Copy study A |
| `variant_b_input_text_readonly.json` | Copy study B |
| `variant_c_textblock_monospace.json` | Copy study C (same layout as production) |

Regenerate:

```bash
python3 scripts/export_teams_tap_card_v2_variants.py
```

Do not send real TAPs when validating rendering; use the built-in synthetic Adaptive Card test in Teams integration settings.
