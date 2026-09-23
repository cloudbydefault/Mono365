# Mono365

Mono365 is a cross-platform desktop operations console for Microsoft 365
administrators. It is a greenfield project focused on live administration and
operational actions, with report snapshots used only for context and target
discovery.

> **Early development:** v0.2.0-dev provides the application shell and a
> read-only Current Snapshot Engine. Mono365 does not authenticate to Microsoft
> Graph, connect to a tenant, or perform tenant changes.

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

Run the quality checks:

```shell
python -m compileall mono365 tests run.py
pytest -q
```

## Runtime data

Runtime settings, logs, caches, and report snapshots are stored outside the
source tree:

- macOS: `~/Library/Application Support/Mono365/`
- Windows: `%LOCALAPPDATA%\Mono365\`

See [docs/architecture.md](docs/architecture.md) for architecture and safety
boundaries.
