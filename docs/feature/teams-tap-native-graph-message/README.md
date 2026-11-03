# Native Teams TAP message (Graph HTML v2)

Experimental **Graph HTML** layout for Temporary Access Pass sharing with Teams-native **code blocks** (Copy affordance on desktop in tested tenants). This is **not** the production default; operators choose it explicitly in the TAP share dialog or validate via Settings.

## Layout

Each message includes:

- **Mono365** title and **Temporary Access Pass** subtitle (once)
- Per TAP: numbered header (`1 · Display Name`), **Account**, **UPN**, **Credential** + one native code block, **Valid from**, **Expiration**, **One-time use**
- Footer: confidential + post-expiration cleanup note

Multiple TAPs are separated by a rule paragraph (`—`) with blank-line spacing; each TAP keeps its own code block.

## Production vs experiment

| Path | Default? | Module |
|------|----------|--------|
| Standard text message | Share dialog default (index 0) | `tap_message.py` |
| Adaptive Card v2 | Share dialog option (index 1) | `tap_card.py` |
| Native Graph HTML | Share dialog option (index 2), **experimental** | `tap_graph_message.py` |

Settings **Send synthetic native TAP message test…** posts the synthetic bundle only (`SYNTH-CARD-TEST-*`).

## Important: accidental code blocks

Teams parses `<codeblock>` in HTML prose as a code snippet. Do **not** mention the literal tag name in paragraph text. The v2 builder avoids that wording (the earlier codeblock-only experiment paragraph caused a spurious first code block).

## Validation checklist (Teams clients)

1. Settings → Teams integration test → verify 1:1 destination → **Send synthetic native TAP message test…**
2. Desktop: one Copy icon per TAP; copies full synthetic value without selection
3. Repeat on **web** and **mobile** (Copy behavior not guaranteed by Mono365)
4. Optional: TAP share dialog → **Native message (Graph HTML code block)** after product approval for real sends

## Code map

| Module | Role |
|--------|------|
| `mono365/teams/tap_graph_message.py` | Build/validate Graph HTML TAP bodies |
| `mono365/teams/tap_graph_codeblock.py` | Legacy synthetic helpers; delegates to v2 layout |
| `mono365/teams/tap_sharing.py` | `send_tap_share_message` + synthetic native test |
| `mono365/teams/tap_presentation.py` | `NATIVE_GRAPH_HTML` format enum |
| `tests/test_teams_tap_native_graph_message.py` | Structure, escaping, auth send path |

See also [Adaptive Card v2](../teams-tap-card-v2/README.md) and [codeblock experiment notes](../teams-tap-graph-codeblock-experiment/README.md).
