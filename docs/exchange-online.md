# Exchange Online (v0.9)

Mono365 uses Microsoft Graph for most offboarding cleanup. Distribution Groups and
mail-enabled security groups require Exchange Online for membership removal.

## Dependencies

- **PowerShell 7** (`pwsh`) on the operator workstation
- **ExchangeOnlineManagement** module (detected with `Get-Module -ListAvailable`)

Mono365 does not install these automatically. Settings shows remediation text when
something is missing, for example:

`Install-Module ExchangeOnlineManagement -Scope CurrentUser`

## Connection

1. Sign in to Microsoft Graph in Settings.
2. Choose **Connect Exchange Online**.
3. Complete the interactive Microsoft sign-in (MFA as required).

Mono365 passes the current Graph operator UPN only as a login hint. It does not
store passwords, reuse Graph tokens, or scrape browser authentication.

After connect, Mono365 reads `Get-ConnectionInformation` and requires the Exchange
tenant ID to match the active Graph tenant. A mismatch disconnects immediately.

## Offboarding behavior

- Graph direct group inventory identifies Exchange-managed candidates (`mailEnabled`
  cloud groups that are not Unified, dynamic, on-premises, or role-assignable).
- When Exchange is connected, Mono365 verifies each candidate with
  `Get-DistributionGroup` and `Get-DistributionGroupMember` (no tenant-wide DL
  enumeration).
- **Remove direct group memberships** includes verified Exchange memberships in the
  same frozen scope as Graph groups (v0.8 role-assignable groups still use the
  privileged Graph path).

## Supported mutations

**Distribution group membership** — add/remove via allow-listed worker operations.
Dynamic distribution groups and on-premises synchronized groups are preserved.

**Shared mailbox delegation (v0.21)** — manage per-delegate permissions on
shared mailboxes:

- Full Access (grant/remove, optional Outlook auto-mapping on grant)
- Send As (grant/remove)
- Send on Behalf (grant/remove via incremental `Set-Mailbox -GrantSendOnBehalfTo @{Add=…}` / `@{Remove=…}`; unrelated delegates are not replaced)

Discovery uses `Get-EXOMailbox` with `RecipientTypeDetails SharedMailbox`.
Delegate search uses allow-listed `Get-EXORecipient`: ANR for partial
name/alias search, or exact `-Identity` when the query contains `@` (UPN or
SMTP). Only `UserMailbox` results are shown. Graph `User.Read.All` is optional identity
evidence only; `User.Read` sign-in is not sufficient for Graph user directory
lookups. Delegates are revalidated with Exchange `Get-Recipient` before preview.
All mutations run through the Action Center preview and typed confirmation
(`EXCHANGE PERMISSIONS`). PowerShell test Graph auth can exercise discovery UI
but cannot execute permission mutations.

Full Access does not grant Send As; Send As does not grant mailbox access.
Auto-mapping applies only when a **new** Full Access permission is granted;
Mono365 does not remove and re-add an existing ACE to change AutoMapping.

**Distribution list Send As / Send on Behalf (v0.22)** — manage per-delegate
permissions on Exchange distribution groups and mail-enabled security groups
(`MailUniversalDistributionGroup`, `MailUniversalSecurityGroup`) inside the same
Exchange Permission Studio:

- Send As via `Add-RecipientPermission` / `Remove-RecipientPermission`
- Send on Behalf via incremental `Set-DistributionGroup -GrantSendOnBehalfTo @{Add=…}` / `@{Remove=…}`; unrelated delegates are not replaced
- Full Access is not offered for distribution lists
- Dynamic Distribution Groups are not supported and cannot be selected

Discovery uses live allow-listed `Get-DistributionGroup`: ANR for partial
name/alias search, or exact `-Identity` when the query contains `@`. Directory
sync (`IsDirSynced`) is frozen as evidence only; it does not invent an
on-premises mutation path. Delegates remain `UserMailbox` recipients resolved
with the existing Exchange search. All mutations run through Studio review and
typed confirmation (`EXCHANGE PERMISSIONS`). PowerShell test Graph auth can
exercise discovery UI but cannot execute permission mutations. After a mutation,
Mono365 rereads Send As (`Get-RecipientPermission`) and Send on Behalf
(`Get-DistributionGroup GrantSendOnBehalfTo`) before claiming verified success.

## RBAC

Successful connection does not prove permission to change a group. Exchange RBAC
failures surface as safe operator messages without inferring admin roles.

## Lifecycle

Exchange sessions are bound to the current Graph tenant/generation. Sign-out,
tenant change, deployment identity change, and application shutdown disconnect
Exchange and stop the persistent `pwsh` worker. Sessions are not persisted across
restarts.

Disconnect, Graph generation change, and shutdown increment a lifecycle epoch
immediately and mark Exchange disconnected. An in-flight Connect that later
finishes interactive authentication cannot keep a `CONNECTED` session; Mono365
best-effort disconnects that stale Exchange session. Application close uses a
single remaining-time budget for disconnect, terminate, and kill — it does not
stack the normal worker invalidation wait on top of the close timeout.
