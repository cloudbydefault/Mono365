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

The v0.1 foundation defines action metadata only and performs no actions.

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
├── config/   # user settings
├── cache/    # replaceable application cache
├── logs/     # application and job logs
└── reports/  # local report snapshots
```

The root is `~/Library/Application Support/Mono365` on macOS and
`%LOCALAPPDATA%\Mono365` on Windows. No real tenant data is committed.

## Package responsibilities

- `mono365.app`: application bootstrap and process lifecycle.
- `mono365.core`: paths, settings persistence, and logging configuration.
- `mono365.reports`: snapshot metadata and compatible filename parsing.
- `mono365.actions`: typed action definitions and registration.
- `mono365.graph`: future Graph authentication and REST adapters.
- `mono365.powershell`: future workload-specific PowerShell adapters.
- `mono365.ui`: shell, design tokens, navigation, commands, and views.

The UI uses a small `QMainWindow` as a composition root with a persistent
navigation rail and a `QStackedWidget`. Views own their presentation, while a
UI-independent command registry allows navigation and future action commands to
be registered without changing the palette implementation.
