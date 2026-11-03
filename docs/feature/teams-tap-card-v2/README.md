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
| Credential area | Accent monospace `TextBlock` | Bordered inner **`Container`** + monospace **`TextBlock`** (production) |
| Card actions | None | Still **none** (no submit / URL actions on TAP cards) |

Production messages and the **synthetic Adaptive Card test** use the same default builder. There is **no** copy icon and **no** card actions.

## Schema verification: `Input.Text` is not a safe read-only field

We checked the official Adaptive Cards **1.5** `Input.Text` definition ([schema explorer](https://learn.microsoft.com/en-us/adaptive-cards/schema-explorer/input-text)). Supported properties include `id`, `value`, `placeholder`, `isMultiline`, `maxLength`, `regex`, `style`, `inlineAction`, `label`, `isRequired`, and `errorMessage` — **`isReadOnly` is not defined**.

Adaptive Cards schemas are **strict**; unknown properties are invalid ([Adaptive Cards schemas repo](https://github.com/microsoft/AdaptiveCards/tree/main/schemas)). Teams may ignore or strip undeclared properties, so **`isReadOnly` must not be used** to enforce behavior.

Teams behavior for supported `Input.Text`:

- Renders as a **text input**; users can change the value locally in the client.
- Values are only transmitted to a backend when the card defines **`Action.Submit`** / execute handlers (Mono365 deliberately omits all actions on TAP cards).
- `style: "password"` only **masks** display; it does not make the field non-editable and is unsuitable for TAP sharing ([Teams card formatting](https://learn.microsoft.com/en-us/microsoftteams/platform/task-modules-and-cards/cards/cards-format)).

**Conclusion:** There is **no** schema-valid, genuinely non-editable “entry box” for static Graph-posted Adaptive Cards. A true read-only copy control would require unsupported actions (for example clipboard APIs) or an interactive bot/service — both out of scope.

## Production credential rendering (supported, non-editable)

Default mode **`TEXT_BLOCK`**: exact TAP string in a nested **`Container`** (`style: emphasis`, `showBorder: true`) with monospace accent **`TextBlock`**.

- **Non-editable:** plain text, not an `Input.*` element.
- **Copy:** user selects the monospace pass text in Teams (desktop/web/mobile). No one-click copy button exists in our Graph attachment model.
- **Field-like appearance:** inner bordered box within the account container — closer visually to a credential slot without pretending to be a read-only form control.

Mono365 does **not** claim a copy icon or read-only input for Graph-posted cards.

## Copy UX study (synthetic JSON exports)

Three variants remain exported (`scripts/export_teams_tap_card_v2_variants.py`) using synthetic `SYNTH-CARD-TEST-*` values:

| Variant | Element | Role |
|---------|---------|------|
| A | `CodeBlock` / `PlainText` | Desktop/web experiment; not mobile-safe |
| B | `Input.Text` with prefilled `value` only | **Study only** — editable appearance, no `isReadOnly` |
| C | Bordered `TextBlock` box | **Same as production** |

### A — `CodeBlock`

Read-only per Teams docs on desktop/web; poor mobile support; copy/select reported unreliable in some clients ([teams.ts#234](https://github.com/microsoft/teams.ts/issues/234)).

### B — `Input.Text` (study only)

Prefilled value for Teams UX experiments. **Not used for production** because inputs look editable and lack a valid read-only property.

### C — Bordered monospace `TextBlock` (production)

Preferred for actual Teams behavior across clients.

## What native Teams cards cannot do

- No **`Action.CopyToClipboard`** or copy icon in static Graph-posted cards.
- No embedding TAPs in **URLs** or external hosting.
- No **JavaScript** / custom HTML clipboard hacks.
- No **“Remove TAP”** button on the card without `Action.Submit` + a registered action handler (bot/service).

## Revoke / future Mono365-side action (not on the card)

Revoking or removing a shared pass from **inside** the Teams card would require **`Action.Submit` or `Action.Execute`** handled by an interactive backend. Mono365 today sends **one-way** chat messages via Graph without that infrastructure.

**Future work (app UI):** an operator action in Mono365 (for example share history or cleanup) to record revoke intent and guide follow-up (delete message via Graph where permitted, operator communication). That stays in the desktop app, not in the Adaptive Card body.

## Compatibility notes

- **Graph attachment shape** unchanged.
- **Payload size** and **10 TAP** bundle cap unchanged.
- **Exact TAP strings** preserved; whitespace-padded secrets still rejected at build time.

## Artifacts

| File | Purpose |
|------|---------|
| `adaptive-card-v2-production.json` | Default card for real shares and synthetic tests |
| `variant_a_codeblock_plaintext.json` | Copy study A |
| `variant_b_input_text_readonly.json` | Copy study B (prefilled input; name retained for diff history) |
| `variant_c_textblock_monospace.json` | Copy study C (matches production layout) |

Regenerate:

```bash
python3 scripts/export_teams_tap_card_v2_variants.py
```

Validate in **Teams clients** (not only Adaptive Card Designer). Designer preview can differ from desktop/web/mobile Teams rendering.

Do not send real TAPs when testing; use the synthetic Adaptive Card test in Teams integration settings.

For native Graph HTML `<codeblock>` copy experiments, see `docs/feature/teams-tap-graph-codeblock-experiment/README.md`.
