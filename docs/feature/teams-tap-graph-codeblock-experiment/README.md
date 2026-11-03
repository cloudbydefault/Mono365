# Graph HTML codeblock copy UX experiment

Isolated synthetic test for Microsoft Teams **native Graph HTML** TAP layout (v2) — not Adaptive Card `CodeBlock` elements. Production rich-card default remains Adaptive Card v2; native Graph HTML is an **optional share format** and Settings experiment only until approved.

## What Microsoft Graph supports

When posting a chat message with `body.contentType: "html"`, Teams accepts a **`codeblock`** element in the message body ([Teams messaging overview](https://learn.microsoft.com/en-us/graph/teams-messaging-overview), [chatMessage POST](https://learn.microsoft.com/en-us/graph/api/chatmessage-post?view=graph-rest-1.0)):

```html
<codeblock class="plaintext"><code>SYNTH-CARD-TEST-0001</code></codeblock>
```

- `class="plaintext"` (or empty class) renders as plain text; language classes enable highlighting.
- Do **not** send pre-highlighted `hljs` markup; Graph does not support highlighted code on send.
- HTML-escape credential text inside `<code>`.

This uses the **same** `ChatMessage.Send` permission as existing Teams test sends. No new Graph scopes, bots, or external hosting.

## Copy button hypothesis

Third-party Teams formatting references describe Graph-posted `codeblock` messages as rendering with Teams’ native code-snippet UI, which **may** include a **Copy** affordance on desktop/web — unlike Adaptive Card `CodeBlock`, which is a separate element with reported selection/copy limitations.

**Mono365 cannot guarantee** one-click copy until validated in your tenant on:

- Teams **desktop**
- Teams **web**
- Teams **mobile**

The experiment message is labeled so operators know it is synthetic.

## How to test in the app

1. Open **Settings → Teams integration test** (Checkpoint A dialog).
2. Choose **One verified test user (1:1 chat)**, enter a test coworker UPN, click **Verify destination**.
3. Click **Send synthetic native TAP message test…**
4. Confirm in the themed dialog (same destination review as the Adaptive Card synthetic test).
5. In Teams, open the chat and check:
   - **Mono365** header and account/UPN fields
   - **One** native code block per TAP (no extra block from markup in prose)
   - **Copy** copies **exactly** `SYNTH-CARD-TEST-0001` without manual selection

Compare with **Send synthetic Adaptive Card test…** on the same chat.

Full layout documentation: [Native Graph HTML TAP message v2](../teams-tap-native-graph-message/README.md).

## Security boundaries

| Rule | Implementation |
|------|----------------|
| Synthetic values only | `require_synthetic_graph_codeblock_secret()` allows `SYNTH-CARD-TEST-*` only |
| No real TAPs | Production `send_tap_share_message` unchanged; experiment uses separate API |
| No card actions | HTML body only; no `Action.Submit` / URLs |
| No clipboard hacks | No custom HTML/JS; no `Action.CopyToClipboard` |
| Production unchanged | Adaptive Card v2 remains the production rich-card format |

## Coexistence with Adaptive Card in one message

Graph allows HTML `<attachment id="…">` placeholders plus `attachments[]` in the same message (production Adaptive Card path).

If the Adaptive Card JSON **also** embeds the TAP, combining both in **one** message **duplicates** the credential in chat (`combined_message_duplicates_credential()` in tests). Mono365 **does not send** combined messages in the UI experiment.

**Recommendation:** keep experiments as **separate messages** — either Graph codeblock **or** Adaptive Card, not both with the same secret.

## If copy UX is still insufficient

If Teams clients do **not** provide a reliable built-in Copy for Graph `codeblock` on desktop/web/mobile:

- **Keep production** on the current Adaptive Card (bordered monospace `TextBlock` box).
- Do **not** add bots, URL tricks, or non-native clipboard actions.
- Document the limitation for stakeholders; manual selection remains the fallback.

## Code map

| Module | Role |
|--------|------|
| `mono365/teams/tap_graph_message.py` | Native Graph HTML TAP message v2 builder |
| `mono365/teams/tap_graph_codeblock.py` | Synthetic helpers; delegates to v2 layout |
| `mono365/teams/tap_sharing.py` | `send_synthetic_tap_native_graph_message_test_message()` |
| `mono365/ui/teams_integration_test_dialog.py` | Settings synthetic test button |
| `tests/test_teams_tap_native_graph_message.py` | v2 structure, multi-TAP, send path |
| `tests/test_teams_tap_graph_codeblock.py` | Synthetic guard + coexistence tests |
