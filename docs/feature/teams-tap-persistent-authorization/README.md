# Persistent Teams TAP sharing authorization

Operators enable real Temporary Access Pass transmission from **Settings → Teams integration**.

## Storage

- File: `config/teams_tap_sharing_authorization.json` under the Mono365 application data directory.
- Records bind `enabled` to an Entra **tenant ID** and signed-in **operator object ID** only.
- No TAP values, Teams message bodies, or tokens are stored.
- If the file is absent, there is no persistent record (legacy environment variables may still apply).
- A file with `"records": []` is a valid empty configuration.
- A file that exists but omits `records`, sets `records` to null, or contains malformed records fails closed.

## Operator identity

Real TAP transmission requires a signed-in Graph session whose operator has a valid Entra object ID (UUID). Legacy environment variables do not bypass this requirement.

## Legacy environment variables

For backward compatibility, when no persistent record exists for the current tenant and operator:

- `MONO365_TEAMS_TAP_SHARING_APPROVED=1`
- `MONO365_TEAMS_TAP_SHARING_TENANT_ID=<tenant>`

still authorize real sends when the signed-in tenant matches.

An explicit **Disabled** choice in Settings (persisted `enabled: false`) overrides stale environment variables for that tenant and operator.

## Screenshots

Regenerate:

```bash
QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_tap_sharing_settings.py
QT_QPA_PLATFORM=offscreen python3 scripts/capture_teams_tap_share_dialog.py
```
