# Microsoft Entra app registration for Mono365

Mono365 v0.4 uses a tenant-bound MSAL public-client application and direct
Microsoft Graph REST requests. It does not use a client secret, certificate,
application permissions, username/password flow, or an embedded browser.

## Register the application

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

Enter the tenant and client IDs in Mono365 Settings. They are configuration
identifiers, not OAuth secrets, but real production IDs should remain in local
runtime settings and must not be committed to source control.

## Read-only delegated permissions

Add only the delegated permissions needed by the v0.4 validation features:

- `User.Read` — sign-in and `/me`
- `User.Read.All` — live user resolution
- `Device.Read.All` — directory-device resolution using `deviceId`
- `DeviceManagementManagedDevices.Read.All` — Intune managed-device resolution
- `DeviceManagementServiceConfig.Read.All` — Windows Autopilot identity
  resolution

No `ReadWrite` permission is required. `Directory.Read.All` is not used as a
shortcut. Tenant policy may require administrator consent for some read scopes.
Mono365 remains usable in permission-limited mode when only a subset has been
consented.

Future action versions will add narrowly scoped permissions incrementally. Do
not pre-consent future write permissions for v0.4.

## Session and tenant safety

Sign-in opens the system browser through MSAL `PublicClientApplication` using
the configured tenant-specific authority:

`https://login.microsoftonline.com/{tenant-id}`

Mono365 validates the authenticated tenant claim against the configured tenant.
A mismatch rejects the session and prevents live queries. Tokens stay in MSAL's
in-memory cache for the application session, are never written to
`settings.json`, and are cleared from Mono365 state on Sign Out. Restarting the
application may require signing in again.
