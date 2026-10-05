# Coco functional parity

Mono365 is Coco's modern operational successor. Functional parity is the
objective; Coco's old layout, large action-button grids, internal PowerShell
architecture, and implementation details are not.

Status definitions:

- **IMPLEMENTED**: available in the current Mono365 development build.
- **FOUNDATION**: shared architecture or targeting exists; operation is not live.
- **PLANNED**: retained product requirement for a later version.
- **REPLACED**: fulfilled by a dedicated product rather than Mono365.

## User operations

- Create User — **PLANNED**
- Invite Guest — **PLANNED**
- Offboard Users — **IMPLEMENTED** (v0.7 validated on test tenant: disable, revoke sessions, optional direct group/license cleanup)
- Revoke User Sessions — **IMPLEMENTED** (live Graph, preview, confirmation, audit)
- Disable Users — **IMPLEMENTED** (live Graph, preview, typed confirmation, verify)
- Delete Users — **FOUNDATION**
- Reset user password(s) — **IMPLEMENTED** (strong, passphrase, and manual modes; live Graph validation; Action Center + typed RESET confirmation)
- Temporary Access Pass — **IMPLEMENTED** (options dialog, Action Center preview, typed TAP confirmation)

## Access and Exchange

- Manage Group Memberships — **IMPLEMENTED** (v0.15: add/remove direct memberships for basket user targets; Microsoft Graph static groups and Exchange distribution / mail-enabled security groups when Exchange is connected; preview and typed GROUPS confirmation)
- Manage user access packages — **IMPLEMENTED** (v0.16: direct administrator assignment policies; delivered-assignment removal; approval/request/automatic policies visible but not manually assignable; no interactive policy-question answering; asynchronous Entra requests may show Acknowledged delayed)
- Shared mailbox permissions (Full Access, Send As, Send on Behalf) — **IMPLEMENTED** (v0.21; Exchange Online PowerShell; Action Center preview)
- Distribution list members — **IMPLEMENTED** (v0.24; add and remove membership; MailUniversalDistributionGroup and MailUniversalSecurityGroup; no Dynamic Distribution Groups; directory-synchronized groups blocked)
- Distribution list Send As / Send on Behalf — **DORMANT** (v0.22 helpers remain in-tree; not the user-facing Exchange DL workflow)

## Device operations

- Autopilot Assignment — **PARTIAL / READ-ONLY WORKFLOW COMPLETE** (live Autopilot
  inventory; multi-device selection; exactly one target user; assign / reassign /
  no-change classification; Action Center execution and Graph assignment mutation
  intentionally pending pass 2)
- Autopilot Cleanup — **IMPLEMENTED / DESTRUCTIVE WITH VERIFIED SAFETY GATE**
  (v0.19: Autopilot device cleanup selects eligible registrations, reviews them
  in Action Center, then deregisters by exact Autopilot object ID. Intune-first
  is mandatory — only AutopilotIntuneCorrelation.ABSENT may execute; assigned
  Autopilot users are unassigned before DELETE. No bulk serial
  `deleteDevices`, no mutation retries, verification is exact-ID 404.
  Intune managedDevice and Entra `/devices` records are not deleted.)
- Intune Device Cleanup — **IMPLEMENTED / DESTRUCTIVE WITH VERIFIED SERVER-SIDE SAFETY GATE**
  (v0.20: Intune device cleanup selects eligible stale devices, reviews them in
  Action Center, then deletes by exact `managedDevice` ID using Microsoft Graph
  v1.0 `DELETE /deviceManagement/managedDevices/{id}`. Mutation never retries.
  Verification is exact-ID 404 of the Intune managed-device record only — client
  Retire/Wipe completion is not verified. Windows/Apple/macOS Delete is expected
  to Retire; corporate Android enrollments are expected to Wipe; unknown Android
  enrollment is blocked. Wipe-effect Delete is limited to one device per
  operation; Retire-effect Delete is limited to 25. Mixed Retire+Wipe scopes are
  blocked. Entra `/devices` records are not deleted. Autopilot registrations are
  not deregistered and are optional evidence only. Explicit `/wipe` and `/retire`
  endpoints are not called.)

## Administrative utilities

- Asset Handover — **IMPLEMENTED** (v0.25: local SQLite custody ledger;
  immutable Supply and Return events; outstanding asset tracking derived from
  Supply minus Return; live Graph user and Intune managed-device resolution
  with manual fallback; searchable history; handwritten and typed signatures;
  signed PDFs with SHA-256 evidence. Improves on Coco with append-only events,
  outstanding custody, live resolution, searchable history, and signed PDFs.
  Read-only against Graph / Intune — no tenant mutation, no Jira or ServiceNow.)
- Resolve UPNs — **IMPLEMENTED** (standalone Tools utility: paste display names /
  UPNs / emails / object IDs, bulk exact live Graph resolution, assisted review
  for unresolved rows, copy UPNs or tab-separated input→UPN mapping; distinct from
  Action Center assisted target resolution; read-only, no tenant mutation)
- Resolve Devices / Serials — **IMPLEMENTED** (live Graph; Intune managed devices;
  optional Entra and Autopilot correlation; bulk paste; serial, device name,
  managed name, and UPN lookup; clipboard serial, mapping, and details output;
  read-only; no fuzzy resolution)
- Compare User Groups — **IMPLEMENTED** (compare live direct memberships by
  object ID; copy selected memberships via Action Center for Microsoft Graph
  static cloud groups and Exchange Online Distribution / mail-enabled security
  groups when Exchange is connected; dynamic, synchronized, and privileged
  groups remain unsupported)
- Compare Entra Roles — **IMPLEMENTED** (live Graph; direct active directory
  role assignments and direct PIM eligibility; scope-aware comparison by role
  definition ID; read-only; indirect role-assignable-group privilege not
  included)
- Logs / Activity — **FOUNDATION**

## Targeting and discovery

- Selected Mode — **IMPLEMENTED**
- Paste Mode for user UPN/email targets — **IMPLEMENTED**
- Smart Search — **FOUNDATION** through global current-data user/device search
- Bulk UPN targeting diagnostics — **IMPLEMENTED** for current snapshots
- Session target basket — **IMPLEMENTED**
- Snapshot provenance — **IMPLEMENTED**
- Tenant-bound read-only Graph connection — **IMPLEMENTED**
- Live user/device target resolution and validation — **IMPLEMENTED**
- Multi-service device evidence and conflict blocking — **IMPLEMENTED**
- Validation eligibility for future actions — **FOUNDATION**

## Product boundaries

- Historical investigation, comparisons, timelines, and point-in-time
  reconstruction — **REPLACED** by Diffasaurus.
- Janitor / Data Hygiene — **REPLACED** by Janitor365; Mono365 will not
  duplicate the dedicated hygiene and governance engine.
- Tenant-changing Graph and Exchange actions — **PLANNED** behind explicit
  resolution, validation, preview, execution, verification, and audit stages.

Mono365 preserves Coco's fast operational launcher workflow while using live
Graph validation, explicit preview, confirmation, execution, verification where
meaningful, and structured audit. v0.5 implements the first Identity mutations
(Revoke User Sessions and Disable Users); other Coco operations remain
FOUNDATION or PLANNED.

### Offboard users — v0.7 validated scope

**Core (always):** disable account; revoke sign-in sessions (skipped for external
users with explicit warning).

**Optional (operator opt-in):** remove direct group memberships (supported
ordinary direct cloud groups plus direct role-assignable group memberships when
privileged Graph access is available); remove directly assigned licenses.

Mono365 preserves dynamic, on-premises synchronized, distribution,
mail-enabled security, and unverifiable groups. Role-assignable membership removal
uses an explicit privileged Graph boundary and pre-mutation metadata
revalidation (safer than legacy Coco group enumeration alone). Exchange/DL
cleanup is not in v0.8.

**Validated manually** against the real test tenant (PR #13).

### Offboard users — v0.8 development scope

**Advanced Graph cleanup (optional, default OFF):** remove manager relationship;
remove direct Enterprise Application app-role assignments; remove delivered
Access Package assignments; remove direct active Entra directory role assignments;
remove eligible/PIM directory role assignments.

**Out of v0.8:** Exchange Online / distribution list cleanup (planned v0.9);
user deletion; group-inherited app roles; devices; Autopilot/Intune cleanup.

**Status:** live-tenant validation completed for v0.8 scope (PR #14).

### Offboard users — v0.9 Exchange/DL scope

**Exchange-managed direct memberships** (Distribution Groups and mail-enabled
security groups) are discovered from Graph direct inventory, verified in Exchange
Online when connected, and removed via a persistent PowerShell 7 worker using
`Remove-DistributionGroupMember`. Mono365 does not tenant-wide enumerate every DL
like legacy Coco; dynamic and on-premises mail groups remain preserved.

**Status:** development until live validation (v0.9).

### Reset password — intentional differences from Coco

- **Unique credentials in bulk** — Mono365 always generates a separate password or
  passphrase per user; shared bulk passwords are not offered.
- **Action Center + typed RESET** — options flow through a non-secret preview, then
  Execute with typed confirmation; there is no direct Run button in the options dialog.
- **No automatic clipboard copy** — secrets are copied only when the operator presses
  Copy or Copy all credentials on the one-time result dialog.
- **Copy all** — available for two or more credentials, with an explicit confirmation
  and digest-based clipboard cleanup after 60 seconds when unchanged.
- **Passphrase mode** — EFF large wordlist (offline, bundled); Graph still validates
  against tenant password and banned-password policies.
- **Force change at next sign-in** — required and fixed for the Graph reset flow
  (checked and disabled in the UI).
