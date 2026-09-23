# Mono365

Mono365 is a cross-platform desktop operations console for Microsoft 365
administrators. It is a greenfield project focused on live administration and
operational actions, with report snapshots used only for context and target
discovery.

> **Early development:** v0.1 provides the application shell and domain
> foundations only. Mono365 does not authenticate to Microsoft Graph, connect to
> a tenant, or perform tenant changes.

## Product boundaries

- **Mono365**: live administration and operational actions
- **Diffasaurus**: historical investigation and reporting
- **Janitor365**: hygiene and governance

Report snapshots are never authoritative for destructive operations. Future
actions will resolve and validate targets against live Microsoft 365 state
before execution.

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
