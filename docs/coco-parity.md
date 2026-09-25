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
- Offboard Users — **FOUNDATION** (launcher visible; not implemented)
- Revoke User Sessions — **IMPLEMENTED** (live Graph, preview, confirmation, audit)
- Disable Users — **IMPLEMENTED** (live Graph, preview, typed confirmation, verify)
- Delete Users — **FOUNDATION**
- Reset user password(s) — **IMPLEMENTED** (Coco-style configurable password reset + live Graph validation)
- Temporary Access Pass — **IMPLEMENTED**

## Access and Exchange

- Manage Group Memberships — **PLANNED**
- Manage Access Packages — **PLANNED**
- Exchange Mailbox Permissions — **PLANNED**

## Device operations

- Autopilot Assignment — **FOUNDATION** (current device targeting only)
- Autopilot Cleanup — **FOUNDATION**
- Intune Device Cleanup — **FOUNDATION**

## Administrative utilities

- Asset Handover — **PLANNED** and explicitly in Mono365 scope
- Resolve UPNs — **FOUNDATION** through current-snapshot Paste Mode
- Resolve Devices / Serials — **FOUNDATION** through current device search
- Compare User Groups — **PLANNED** as an operational current-state utility,
  not historical comparison
- Compare User Roles — **PLANNED** as an operational current-state utility,
  not historical comparison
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
