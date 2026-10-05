# Microsoft Entra app registration for Mono365

Mono365 v0.4 uses direct Microsoft Graph REST requests (no Graph SDK in the
Python client). It does not use a client secret, certificate, application
permissions, username/password flow, or an embedded browser for deployment
authentication.

## Test mode without registration

For local experimentation only, you can sign in **without** creating
`deployment.json`:

1. Install [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell).
2. Install the Graph authentication module (current user scope is fine):

   ```powershell
   Install-Module Microsoft.Graph.Authentication -Scope CurrentUser
   ```

3. Open Mono365 **Settings**.
4. Choose **Sign in with Microsoft** (PowerShell test sign-in; same Connect-MgGraph
   flow as Coco).

Mono365 runs a one-shot PowerShell probe equivalent to:

```powershell
Connect-MgGraph -Scopes "User.Read" -ContextScope Process -NoWelcome
Get-MgContext
Invoke-MgGraphRequest GET https://graph.microsoft.com/v1.0/me
Disconnect-MgGraph
```

No Mono365 client ID or tenant ID is passed. The Microsoft Graph PowerShell
module uses its standard interactive delegated sign-in (browser account picker,
MFA as required).

Test sign-in records account and tenant context only. It does **not** enable
live target validation through Mono365's Python Graph client or future tenant
mutations. Configure deployment authentication before production use.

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
7. Add the redirect URI `http://localhost` under **Mobile and desktop
   applications**. Entra requires this registration for MSAL's interactive
   desktop loopback flow. Mono365 does **not** pass `redirect_uri` to
   `acquire_token_interactive`; current MSAL Python chooses and handles the
   localhost redirect internally when the system browser completes sign-in.
8. Enable public client flow if the portal requires it for the selected desktop
   authentication flow.
9. Do **not** create a client secret or upload a certificate.

## Deployment configuration

After registration, create Mono365 deployment configuration:

1. Open Mono365 **Settings**.
2. Choose **Advanced deployment setup…**
3. Enter optional organization name, tenant ID, and application (client) ID.
4. Save deployment configuration.
5. Use **Deployment readiness** in the same dialog:
   - **Check configuration** (read-only)
   - **Configure missing permissions** (typed `CONFIGURE APP` confirmation)
   - **Grant admin consent…** (typed `GRANT CONSENT` confirmation; separate from adding permissions)

The Deployment Assistant does **not** create the App Registration. It uses a
one-shot administrative Microsoft Graph PowerShell sign-in with **operation-specific**
least-privilege scopes on the Graph PowerShell client only (for example
`Application.Read.All` + `Directory.Read.All` for read-only check, `Application.ReadWrite.All`
only when configuring the app registration, and `DelegatedPermissionGrant.ReadWrite.All`
only when granting admin consent). Those management scopes are **never** added to
the Mono365 app. The bootstrap session is process-scoped and always disconnected;
tokens are not written to disk, logs, or settings.

Desired delegated Microsoft Graph permissions come from
`mono365.graph.capabilities` (`deployment_graph_scopes()`), not a second hardcoded
list. Extra permissions already on the app are preserved and reported as
additional. Success requires Graph readback, not merely an accepted PATCH.

After permissions or consent change, sign out of Mono365 and sign in again so
the runtime MSAL session can acquire the new scopes.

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

Grant only delegated permissions required for read-only validation in v0.4:

| Permission | Purpose |
| --- | --- |
| `User.Read` | Baseline sign-in and operator identity |
| `User.Read.All` | Resolve users for live validation |
| `Device.Read.All` | Resolve Entra directory devices |
| `DeviceManagementManagedDevices.Read.All` | Resolve Intune managed devices |
| `DeviceManagementServiceConfig.Read.All` | Resolve Autopilot devices |

Admin consent may be required for directory-wide read scopes. Mono365 requests
only `User.Read` at interactive sign-in and probes optional scopes silently
after connection in deployment mode.

## Action permissions (v0.5)

Production Identity actions use separate least-privilege delegated permissions.
Grant these only when operators should run mutations from Mono365:

| Permission | Purpose |
| --- | --- |
| `User.RevokeSessions.All` | Revoke user sign-in sessions |
| `User.EnableDisableAccount.All` | Disable user accounts |
| `UserAuthenticationMethod.ReadWrite.All` | Reset passwords (Microsoft-generated password mode) |
| `UserAuthMethod-TAP.ReadWrite.All` | Create Temporary Access Passes |

Optional Offboarding access-cleanup permissions (v0.7). Mono365 probes these
separately; missing optional permissions do not fail the Graph connection:

| Permission | Purpose |
| --- | --- |
| `GroupMember.Read.All` | Enumerate direct group memberships for offboarding preview |
| `Group.Read.All` | Read authoritative group metadata for safe removable vs protected classification (required only when optional group cleanup is selected) |
| `GroupMember.ReadWrite.All` | Remove ordinary direct group memberships (`DELETE .../members/.../$ref` only; no user or group delete) |
| `RoleManagement.ReadWrite.Directory` | Additionally required to remove direct memberships from role-assignable groups (same `.../members/.../$ref` path; membership only) |
| `LicenseAssignment.ReadWrite.All` | Remove directly assigned licenses (`assignLicense`) |

`Group.Read.All` is optional for core Offboarding (disable account and revoke sessions).
Mono365 requires it together with `GroupMember.Read.All` and `GroupMember.ReadWrite.All`
before optional direct group membership removal is offered.

Group membership removal and license assignment changes are role-sensitive.
Role-assignable group membership changes also require a supported Entra
administrator role for the signed-in operator; Mono365 does not verify that
role. Mono365 surfaces Graph `403` responses as safe authorization failures
without inferring Entra administrator roles.

Optional **advanced Offboarding** permissions (v0.8). Probed separately; all
default OFF in the Offboarding options dialog. Missing scopes do not fail
baseline Graph connection:

| Permission | Purpose |
| --- | --- |
| `User.ReadWrite.All` | Remove user manager relationship (`DELETE .../manager/$ref` only) |
| `AppRoleAssignment.ReadWrite.All` | Discover and remove direct user Enterprise Application app-role assignments |
| `EntitlementManagement.Read.All` | Discover delivered Access Package assignments (`state eq 'Delivered'`) |
| `EntitlementManagement.ReadWrite.All` | Submit `adminRemove` Access Package assignment requests |
| `RoleManagement.Read.Directory` | Discover direct directory role assignments |
| `RoleManagement.ReadWrite.Directory` | List assignments and remove direct directory roles (ReadWrite alone is sufficient for discovery when Read is not in the session) |
| `RoleEligibilitySchedule.Read.Directory` | Discover eligible/PIM role schedules |
| `RoleEligibilitySchedule.ReadWrite.Directory` | List eligibility schedules and submit PIM `adminRemove` requests (ReadWrite alone is sufficient for discovery when Read is not in the session) |

Advanced scopes are required only when the matching optional cleanup is selected.
Directory role and PIM mutations typically require suitable Entra administrative
roles in addition to delegated permissions; Mono365 does not infer operator roles.

### Access Package assignments (Entitlement Management)

Delegated OAuth scopes (`EntitlementManagement.Read.All` /
`EntitlementManagement.ReadWrite.All`) indicate the app registration is allowed
to call the Graph APIs. They do **not** prove the signed-in operator holds an
Entra administrative role that Microsoft Graph accepts for those calls. Mono365
does not verify operator roles; Graph `403` responses are shown as safe
authorization failures referencing delegated permission **or** signed-in
administrator role.

`EntitlementManagement.Read.All` is sufficient for **discovery** of delivered
assignments in the Offboarding options dialog. `EntitlementManagement.ReadWrite.All`
is the higher-privileged scope Microsoft Graph also accepts for listing
assignments and for `adminRemove`. Operators who will perform Access Package
cleanup can grant **ReadWrite.All alone** from an OAuth perspective; Mono365
acquires that token for discovery when Read.All is not present in the session.
Removal still requires ReadWrite.All in the active session.

For **directory roles**, `RoleManagement.Read.Directory` supports discovery only.
`RoleManagement.ReadWrite.Directory` is accepted by Microsoft Graph for listing
`roleAssignments` and for deleting direct assignments. Operators performing role
cleanup may grant ReadWrite.Directory alone; Mono365 falls back to that token when
Read.Directory is not acquired.

For **PIM eligibility**, `RoleEligibilitySchedule.Read.Directory` supports
discovery only. `RoleEligibilitySchedule.ReadWrite.Directory` is accepted for
listing `roleEligibilitySchedules` and for `adminRemove`. ReadWrite alone is
sufficient for discovery when the Read scope is not in the session.

Microsoft documents supported built-in roles (examples; tenant policy may vary):

**Read assignments** (`EntitlementManagement.Read.All`), for example:

- Catalog Reader
- Catalog Creator
- Access Package Manager
- Security Reader
- Global Reader
- Compliance Administrator
- Security Administrator
- Identity Governance Administrator

**adminRemove** (`EntitlementManagement.ReadWrite.All`), for example:

- Access Package Assignment Manager
- Access Package Manager
- Catalog Owner
- Identity Governance Administrator

`User.Read.All` remains required for Disable User live state and post-change
verification (`accountEnabled`). These action permissions require administrator
consent. Mono365 probes them silently after deployment sign-in; it does not
prompt for them during baseline `User.Read` interactive login.

Do not substitute `Directory.ReadWrite.All` for scoped Offboarding permissions.
`User.ReadWrite.All` is optional and used only for manager removal when that
cleanup is explicitly selected.

Disable User also requires a supported Microsoft Entra administrator role in
addition to the delegated Graph permissions above. Mono365 does not infer
operator roles in v0.5; Graph `403` responses are shown as safe authorization
failures.

- For ordinary user accounts, **User Administrator** is the least-privileged
  supported Entra role for disabling accounts.
- For privileged administrator accounts, **Privileged Authentication
  Administrator** is required, subject to Entra sensitive-action rules.

Reset Password and Temporary Access Pass are role-sensitive operations.
Mono365 v0.6 submits an administrator-provided temporary password through
`resetPassword(newPassword)`. Microsoft Graph requires the user to change that
password at next sign-in. Graph validates tenant banned-password and password
policy; Mono365 does not infer policy or administrator roles. Self-service reset
for the signed-in operator and external B2B guests are blocked. Synchronized
on-premises users may be eligible when Entra password writeback is configured;
Mono365 does not query writeback configuration and surfaces Graph/LRO failures
safely when reset cannot complete. Passwords and TAP codes are shown once in
memory and are never written to audit logs, settings, or disk.

Temporary Access Pass lifetime and one-time use are controlled by tenant TAP
policy. Creating a new TAP can replace an existing usable TAP for the user.

## Token and secret handling

Access tokens, refresh tokens, and MSAL account caches stay in process memory
only for deployment sessions. They are never written to `settings.json` or
`deployment.json`, and are not logged.
