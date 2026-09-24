# Microsoft Entra app registration for Mono365

Mono365 v0.4 uses direct Microsoft Graph REST requests (no Graph SDK, no
PowerShell). It does not use a client secret, certificate, application
permissions, username/password flow, or an embedded browser.

## Development testing without registration

For local experimentation only, you can sign in **without** creating
`deployment.json`:

1. Open Mono365 **Settings**.
2. Choose **Sign in with Microsoft** (development sign-in mode).
3. Complete authentication in the system browser with a work or school account.

Mono365 uses Azure Identity's built-in development application
(`InteractiveBrowserCredential` without an explicit client ID). Baseline
connection requires only `User.Read`. Optional read capabilities may be
permission-limited compared with a fully configured Mono365 app registration.
Development-authenticated sessions are marked as non-production and must not be
used for tenant mutations.

This path is temporary and intended for testing only. Before production use,
register Mono365's own application and save deployment configuration as
described below.

## Register the application (production / deployment)

1. In the Microsoft Entra admin center, open **Identity → Applications → App
   registrations**.
2. Select **New registration**.
3. Enter a name such as `Mono365`.
4. Choose **Accounts in this organizational directory only** (single tenant).
5. Complete registration and record:
   - **Application (client) ID**
   - **Directory (tenant) ID**
6. Open **Authentication** and add the **Mobile and desktop applications**
   platform.
7. Add the redirect URI `http://localhost`.
8. Enable public client flow if the portal requires it for the selected desktop
   authentication flow.
9. Do **not** create a client secret or upload a certificate.

## Deployment configuration

After registration, create Mono365 deployment configuration:

1. Open Mono365 **Settings**.
2. Choose **Advanced deployment setup…**
3. Enter optional organization name, tenant ID, and application (client) ID.
4. Save deployment configuration.

Normal operators then use only **Sign in with Microsoft**. They do not type
tenant or client GUIDs in the main UI.

Deployment identity is stored outside the repository at:

- macOS: `~/Library/Application Support/Mono365/deployment.json`
- Windows: `%LOCALAPPDATA%\Mono365\deployment.json`

Example structure (fake values only):

```json
{
  "organization_name": "Example Corp",
  "tenant_id": "11111111-1111-4111-8111-111111111111",
  "client_id": "22222222-2222-4222-8222-222222222222"
}
```

See `deployment.example.json` in the repository for the same template. Real
tenant and client IDs belong in local runtime data only and must not be
committed to source control.

## Read-only delegated permissions

Grant these delegated permissions. Tenant administrators can pre-consent them
in Entra so operators never see extra prompts after the first sign-in:

- `User.Read` — required baseline for sign-in and `/me`
- `User.Read.All` — live user resolution
- `Device.Read.All` — directory-device resolution using `deviceId`
- `DeviceManagementManagedDevices.Read.All` — Intune managed-device resolution
- `DeviceManagementServiceConfig.Read.All` — Windows Autopilot identity
  resolution

Mono365's interactive sign-in requests only `User.Read`. Optional validation
scopes are then detected silently from permissions that are already granted or
admin-consented. Live target validation never opens additional consent prompts.
If optional scopes are missing, Mono365 remains connected in permission-limited
mode and only the available validation features work.

No `ReadWrite` permission is required. `Directory.Read.All` is not used as a
shortcut. Future action versions will add narrowly scoped permissions
incrementally. Do not pre-consent future write permissions for v0.4.

## Session and tenant safety

Sign-in opens the system browser through MSAL `PublicClientApplication` using
the configured tenant-specific authority:

`https://login.microsoftonline.com/{tenant-id}`

Mono365 validates the authenticated tenant claim against the configured tenant
when the session is established. Later silent access-token acquisition does not
require a fresh ID token. A mismatch rejects the session and prevents live
queries. Changing the configured tenant ID or client ID signs the session out.
In-flight Graph connect/validate work is ignored after sign-out or a
configuration change. Tokens stay in MSAL's in-memory cache for the application
session, are never written to `settings.json` or `deployment.json`, and are
cleared from Mono365 state on Sign Out. Restarting the application may require
signing in again.
