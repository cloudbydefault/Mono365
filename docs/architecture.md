# Mono365 architecture

## Product responsibility

Mono365 is the live administration and operations console in the Microsoft 365
toolset. Diffasaurus owns historical investigation and reporting. Janitor365
owns hygiene and governance. Those responsibilities do not move into Mono365.

## State authority and action safety

Mono365 can consume the latest compatible snapshot from each report family for
dashboards, search context, and target discovery. A snapshot is historical
context, not authoritative live state, and must never directly authorize a
destructive operation.

The future action lifecycle is:

1. Select a target using snapshot context or live search.
2. Resolve the target against live Microsoft 365 state.
3. Validate current state and required permissions.
4. Present an action preview.
5. Require explicit execution.
6. Verify the outcome against live state.
7. write a structured result and audit record.

The action foundation defines metadata only and performs no actions.

## Current Snapshot Engine

Mono365 v0.2 resolves one configured filesystem source: either the local
application-data `reports/` directory or an external/shared directory selected
by the administrator. External paths may be backed by local storage, OneDrive,
SharePoint synchronization, or a network location; Mono365 interacts only with
the filesystem.

`FilesystemReportSource` scans top-level directory entries and parses compatible
filenames. It does not recurse and does not open CSV contents. For each raw
report family, `CurrentSnapshotCatalog` retains the artifact with the newest
timestamp encoded in its filename. All other snapshots contribute only to scan
diagnostics and counts; Mono365 does not expose history or comparisons.

Equal family/timestamp artifacts are resolved deterministically by retaining the
lexicographically first filename. Family names remain exactly as parsed.
Diffasaurus aliases and historical comparison normalization are intentionally
not imported.

The catalog records source availability, current-family snapshots, compatible
and skipped file counts, newest and oldest current timestamps, scan time, and
warnings. A missing or disconnected external source produces an unavailable
catalog rather than an application startup failure. An available empty folder
produces a valid no-data catalog.

`CurrentSnapshotService` owns source resolution and the latest immutable
catalog. `ReportStateController` runs refreshes through Qt's thread pool and
publishes one shared state via signals to the header, Home, Settings, and future
workload views. UI components never scan directories directly.

### Snapshot freshness

Freshness is centralized in `FreshnessPolicy` and describes snapshot age only:

- fresh: age less than or equal to 24 hours;
- aging: over 24 hours and less than or equal to 72 hours;
- stale: over 72 hours;
- no data: no compatible snapshot.

Compatible filenames do not encode a timezone. Capture timestamps are treated
as local wall time and compared with local wall time. This limitation is
explicit; Mono365 does not invent UTC semantics for existing artifacts.

## Current data layer

`CurrentDataService` is the sole application boundary for opening snapshot row
data. `CurrentSnapshotReader` supports UTF-8 BOM, UTF-8, and legacy Windows
CP-1252 exports with comma, semicolon, or tab delimiters. It returns typed
`CurrentReportTable` and `CurrentReportRow` objects and raises explicit decode
or format errors for malformed data. Cell content is treated as inert text.

The service opens only the `ReportSnapshot` selected by
`CurrentSnapshotCatalog` for a requested family. Tables are loaded lazily and
cached. On catalog refresh, cache keys compare snapshot path and encoded capture
timestamp; changed families are invalidated while unchanged families remain
cached. User and device indexes are invalidated only when their source families
change.

`CurrentUserRepository` and `CurrentDeviceRepository` use small adapter alias
sets to isolate UI code from report header variations. Their summaries expose
only present fields and preserve original row values for diagnostics. They are
snapshot-derived operational context, deliberately distinct from future
Graph-resolved live entity models.

`CurrentDataController` performs lazy table loading and indexing through Qt's
thread pool. Stale asynchronous results are discarded by request token so a
catalog refresh cannot publish indexes built from an obsolete snapshot.

## Targeting foundation

`TargetSelectionStore` is one ordered, deduplicated in-session target basket
shared by all views. A `TargetIdentity` retains target type, stable snapshot
identifier, display/primary identifiers, report family, snapshot path, and
capture timestamp. Navigation and report refresh do not destroy selected
targets or their provenance.

Selected Mode adds multi-selected Identity or Device rows to the shared basket.
Paste Mode parses administrative UPN/email input, resolves it only against the
current user repository, and presents resolved, duplicate, and unresolved
diagnostics before adding targets. Global current-data search uses the same
repositories and can add a result to the basket.

No selection authorizes an operation. The required future lifecycle remains:
snapshot target, live Graph resolution, live validation, preview, explicit
execution, verification, and structured audit result.

## Microsoft Graph core and live validation

Deployment identity (`DeploymentConfig` / `deployment.json`) supplies the Entra
application client ID and allowed tenant ID. Operators sign in with the system
browser only; the normal Settings UI does not expose GUID entry fields.
Advanced deployment setup is restricted to administrators preparing an install.
The Deployment Assistant in that dialog inspects and, with explicit confirmation,
configures the existing public-client App Registration. It uses a one-shot
process-scoped Graph PowerShell bootstrap with operation-specific least-privilege
management scopes. Those scopes (including `Application.Read.All`,
`Application.ReadWrite.All`, `Directory.Read.All`, and
`DelegatedPermissionGrant.ReadWrite.All`) are never added to the Mono365
registration itself.

When deployment identity is absent, Mono365 offers Coco-compatible PowerShell
test sign-in (`Connect-MgGraph` via `pwsh` and `Microsoft.Graph.Authentication`).
That one-shot probe records account and tenant context only; it does not give the
Python `GraphClient` a bearer token and does not enable live target validation.

Mono365 v0.4 deployment mode is a tenant-bound MSAL public client. It uses
`PublicClientApplication`, the system browser, and the configured tenant-specific
authority. Entra must register `http://localhost` as a mobile/desktop redirect
URI; MSAL's interactive flow manages that loopback redirect internally (Mono365
does not pass `redirect_uri` to `acquire_token_interactive`). It has no client secret, certificate,
ROPC flow, or embedded browser. MSAL token state remains in memory and is not
part of any UI/session model or settings file.

`GraphCapability` is the central registry for delegated scopes. Interactive
sign-in requests only `User.Read`. Optional validation scopes (`User.Read.All`,
`Device.Read.All`, `DeviceManagementManagedDevices.Read.All`, and
`DeviceManagementServiceConfig.Read.All`) are probed with silent MSAL
acquisition against already-granted or admin-consented permissions. No
read-write scope is present. Missing optional consent creates a
permission-limited session rather than failing sign-in; resolvers that have
their required capability continue to work. Live validation never launches
additional browser consent prompts.

`GraphClient` exposes GET only. It injects authorization internally, uses
bounded timeouts and retries for 429/502/503/504, respects `Retry-After`,
allows one silent reacquisition after 401, parses safe Graph errors and request
IDs, and never logs headers or tokens. Silent token results do not require a
fresh ID token; an established tenant-bound session is reused unless returned
`tid` claims conflict.

Snapshot `UserSummary` and `DeviceSummary` remain separate from `LiveUser`,
`LiveDirectoryDevice`, `LiveManagedDevice`, and `LiveAutopilotDevice`.
`TargetIdentity` carries typed source hints rather than collapsing different
device IDs into one string. Directory-device resolution queries the Graph
`deviceId` property; a snapshot Azure/Entra device ID is never assumed to be a
directory object `id`.

`LiveTargetResolver` records inspectable checks and multi-service evidence.
Strong identity matches can be `VERIFIED`; changed mutable properties are
`VERIFIED_CHANGED`. Missing scopes, not-found results, ambiguous matches,
identity conflicts, insufficient identifiers, disconnection, and errors remain
distinct blocked states. Only verified and verified-changed results are marked
eligible for a future action.

`LiveResolutionStore` is tenant-scoped and session-only. It replaces stale
results by target key, clears on sign-out or tenant/client-id change, rejects
mixed-tenant batches, retains validation timestamps, and never removes the
independent snapshot Targets basket. `GraphStateController` runs browser
sign-in and batch validation outside the Qt GUI thread and drops results whose
session or validation generation no longer matches the current configuration.
Changing tenant ID or client ID resets authentication. v0.4 implements no
mutation, preview execution, or verification.

## Integration boundaries

Microsoft Graph operations will primarily use Python, MSAL, and direct Microsoft
Graph REST calls. Authentication and Graph transport will remain behind the
`mono365.graph` boundary so UI code does not own credentials or HTTP behavior.

PowerShell is reserved for workloads where it is justified, especially Exchange
Online. It will be exposed through a dedicated `mono365.powershell` adapter.
Mono365 will not expose arbitrary script execution or an embedded console.

## Application data

All mutable user and tenant data lives outside the installed application and
repository. `mono365.core.paths` is the single source of truth for these paths.

```text
Mono365/
├── deployment.json  # deployment identity (Entra app + allowed tenant)
├── config/          # operator settings (settings.json)
├── cache/           # replaceable application cache
├── logs/            # application and job logs
└── reports/         # local report snapshots
```

Deployment identity (`deployment.json`) is separate from operator preferences
(`config/settings.json`) and from the in-memory Graph session (browser sign-in,
granted capabilities, tokens). Report source changes never alter deployment
identity. Deployment setup never alters report settings.

The root is `~/Library/Application Support/Mono365` on macOS and
`%LOCALAPPDATA%\Mono365` on Windows. No real tenant data is committed.

## Package responsibilities

- `mono365.app`: application bootstrap and process lifecycle.
- `mono365.core`: paths, operator settings, deployment identity, and logging.
- `mono365.reports`: source configuration, filename-only discovery, freshness,
  current catalog state, and compatible filename parsing.
- `mono365.current_data`: lazy current-table loading, schema adapters, entity
  summaries, indexes, repositories, and cross-family current context.
- `mono365.targets`: session target identity, provenance, selection, and pasted
  identifier resolution.
- `mono365.actions`: typed action definitions and registration.
- `mono365.graph`: tenant-bound MSAL public-client auth, GET-only Graph REST,
  live models, and read-only target resolution.
- `mono365.powershell`: future workload-specific PowerShell adapters.
- `mono365.ui`: shell, design tokens, navigation, commands, and views.

The UI uses a small `QMainWindow` as a composition root with a persistent
navigation rail and a `QStackedWidget`. Views own their presentation, while a
UI-independent command registry allows navigation and future action commands to
be registered without changing the palette implementation.
