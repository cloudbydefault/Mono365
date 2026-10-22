<p align="center">
  <img src="mono365/resources/icons/mono365.png" width="150" alt="Mono365">
</p>

<h1 align="center">Mono365</h1>

Mono365 is a cross-platform desktop operations console for Microsoft 365
administrators. It is a greenfield project focused on live administration and
operational actions, with report snapshots used only for context and target
discovery.

> **Early development:** v0.4.2-dev adds tenant-bound, read-only Microsoft Graph
> sign-in and live target validation. Mono365 does not perform tenant changes.

## Product boundaries

- **Mono365**: live administration and operational actions
- **Diffasaurus**: historical investigation and reporting
- **Janitor365**: hygiene and governance

Report snapshots are never authoritative for destructive operations. Future
actions will resolve and validate targets against live Microsoft 365 state
before execution.

## Current Snapshot Engine

Mono365 discovers compatible top-level CSV snapshot filenames and retains
exactly the newest timestamped artifact for each raw report family. Discovery
uses filenames and filesystem metadata only: CSV rows, headers, and formulas are
not opened or evaluated.

The report source can be either:

- the platform application-data `reports/` folder; or
- an existing external/shared filesystem folder, including synchronized or
  network-backed folders visible to the operating system.

External services are not accessed directly. Missing external folders are
reported as unavailable without preventing the application from starting. An
available empty folder is a valid source with no data.

Freshness describes only the age of the newest compatible snapshot:

- Fresh: up to and including 24 hours
- Aging: over 24 hours and up to and including 72 hours
- Stale: over 72 hours
- No data: no compatible snapshots

Filename timestamps contain no timezone. Mono365 therefore treats them as local
capture wall time; freshness is not a statement about authoritative Microsoft
365 state.

## Current data and targeting

CSV row data is loaded lazily only when a current-data feature requests a report
family. The catalog-selected current snapshot is the only artifact opened;
historical snapshots remain Diffasaurus's responsibility. Loaded tables and
entity indexes are cached, with family-specific invalidation when report refresh
selects a different snapshot.

The Identities and Devices workspaces normalize common operational fields behind
typed repositories instead of spreading CSV column names through UI code.
Global search supports current users and devices by names, UPN/email, serials,
and known identifiers.

The initial repositories understand current `Entra_Users_Properties` with
optional `Entra_Users_Activity` enrichment, plus
`Intune_ManagedDevices_Compliance`, `Intune_Devices_Autopilot`,
`Intune_iOS_Devices`, and `Intune_Android_Devices`. Other compatible families
remain catalog-visible and do not break discovery. Existing iOS/Android
`_Report` filename variants are also accepted without rewriting their raw
family provenance.

Selected Mode uses one session-wide Targets basket shared across workspaces.
Paste Mode accepts newline, comma, semicolon, or tab-separated user UPN/email
values, reports duplicates and unresolved entries, and adds only explicitly
resolved snapshot targets.

Every target retains report family, snapshot file, capture timestamp, and its
stable snapshot identifier. These entities are operational context, not live
Microsoft 365 objects. Future tenant actions must still perform live Graph
resolution, validation, preview, explicit execution, and verification.

## Read-only Microsoft Graph validation

Operators sign in with **Sign in with Microsoft** through the system browser
(Coco-style UX).

**Test mode (no app registration):** If `deployment.json` is absent, Mono365
uses Coco-compatible **Connect-MgGraph** sign-in through PowerShell 7 and the
`Microsoft.Graph.Authentication` module. The system browser opens for delegated
`User.Read`; Mono365 records the authenticated account and tenant from
`Get-MgContext` and `/me` only. This proves connectivity—it does not enable
Python Graph REST live validation or production actions. PowerShell test sign-in
has been validated on a real tenant; v0.4 still has no mutation or action
execution.

**Production / deployment authentication:** Configure Mono365's own Entra app
registration once through **Settings → Advanced deployment setup…** (see
[docs/entra-app-registration.md](docs/entra-app-registration.md)). Deployment
identity (tenant ID and client ID) lives in `deployment.json`, not in operator
settings. The same dialog includes a Deployment Assistant to check the existing
app registration, add missing delegated Microsoft Graph permissions, and grant
tenant-wide admin consent through a separate one-shot administrative PowerShell
session. Mono365 then uses MSAL with a tenant-specific authority, Python Graph
REST, and wrong-tenant protection.

Mono365 is a desktop public client using MSAL for deployment mode.
Interactive sign-in requests only `User.Read`. Optional read capabilities are
detected silently from already granted or admin-consented permissions; live
validation never opens extra consent prompts. Tokens stay in memory only.
Report-source preferences in `settings.json` are independent of deployment
identity and Graph sessions.

Target validation keeps snapshot and live models separate. Users resolve by
strong object ID first, then UPN, with cautious unique mail fallback. Directory
devices resolve snapshot Entra/Azure AD identifiers against Graph's `deviceId`
property—not the directory object's `id`. Intune and Autopilot identifiers are
resolved through their own read-only endpoints, and conflicting multi-service
evidence blocks future action eligibility.

Resolution states distinguish verified, changed, partial, missing, ambiguous,
conflicting, insufficient, permission-limited, disconnected, and error
outcomes. Validation results are timestamped and session-only. v0.4 ends at
validation: it has no mutation API or action execution.

See [docs/entra-app-registration.md](docs/entra-app-registration.md) for
single-tenant app registration and current delegated read permissions.

Mono365 aims for useful functional parity with Coco's administration workflows,
not Coco's layout, large action grids, or embedded PowerShell architecture. See
[docs/coco-parity.md](docs/coco-parity.md).

## Requirements

- Python 3.11 or newer
- macOS or Windows

## Development setup

```shell
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
python -m pip install -r requirements-dev.txt
python run.py
```

Pull requests and pushes to `main` run the same compile and pytest steps through
GitHub Actions (Python 3.11 and 3.14, offscreen Qt).

Run the quality checks locally:

```shell
python -m compileall mono365 tests run.py
pytest -q
```

## Application branding icons

Bundled icons live under `mono365/resources/icons/`:

| File | Purpose |
| --- | --- |
| `mono365.png` | Runtime Qt / general-purpose application icon (`QApplication.setWindowIcon`) |
| `mono365.icns` | Future macOS `.app` bundle icon when Mono365 is packaged natively |
| `mono365.ico` | Future Windows executable and installer icon |
| `ui/*.svg` | Operator Console Phosphor Icons subset (MIT; see `ui/LICENSE`) |

When you run Mono365 from source with `python run.py`, macOS may still show the
Python interpreter in the Dock. The packaged macOS `.app` embeds `mono365.icns`
for Finder/Dock branding.

## macOS Beta

Private macOS beta builds are distributed as a DMG (for example
`Mono365-0.26.0-beta.1-macOS-arm64.dmg`):

1. Download the DMG from the GitHub prerelease.
2. Open it and drag **Mono365** to **Applications**.
3. Launch Mono365 from Applications.

This first beta is **ad-hoc signed and not notarized**. A browser-downloaded
GitHub DMG may receive `com.apple.quarantine`. Gatekeeper or corporate security
software may require explicit approval the first time you open the app. That is
expected for this beta. Do **not** disable Gatekeeper globally.

Production releases will use **Developer ID signing and notarization**.

Exchange Online and the Deployment Assistant still require a **system-installed
PowerShell 7 (`pwsh`)** plus the relevant Microsoft Graph / Exchange Online
modules. The macOS beta does not bundle `pwsh` or those modules. Mono365 reports
a prerequisite error when they are missing.

Build locally from a clean checkout:

```shell
./scripts/build_macos.sh
```

The helper `./scripts/release_macos_beta.sh` prints the exact `gh release create`
command for the prerelease. It does not publish unless you pass `--publish` and
type `YES`.

## Runtime data

Runtime settings, logs, caches, and report snapshots are stored outside the
source tree:

- macOS: `~/Library/Application Support/Mono365/`
- Windows: `%LOCALAPPDATA%\Mono365\`

See [docs/architecture.md](docs/architecture.md) for architecture and safety
boundaries.
