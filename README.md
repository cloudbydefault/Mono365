<p align="center">
  <img src="mono365/resources/icons/mono365.png" width="96" alt="Mono365 logo">
</p>

<h1 align="center">Mono365</h1>
<p align="center"><strong>Microsoft 365 administration, in one desktop console.</strong><br>
A native PyQt6 app for Microsoft Graph, Exchange Online, Intune, and day-to-day admin workflows.</p>

> **Status:** v0.27.0-rc.4 release preparation — feature-frozen for cross-platform user acceptance testing. No v0.27 production release has been published. Windows native testing is still pending.

## What it does

- **Identity:** Disable users, revoke sessions, reset passwords, create Temporary Access Passes, and run guided offboarding.
- **Access:** Add/remove direct group memberships, manage access packages, and compare user groups.
- **Devices & assets:** Browse device records, handle Autopilot and Intune workflows, and generate signed equipment handover PDFs.
- **Exchange:** Manage shared mailbox permissions and distribution list membership.
- **Operator controls:** Preview changes, confirm sensitive operations, review verified/partial/uncertain outcomes, and start each new action with cleared selections.

Live Microsoft 365 data drives operational decisions. Optional report snapshots provide context, not authorization to change tenant objects.

## Screenshots

**Operator Console — Home**

![Mono365 Home screen](docs/operator-console-checkpoint-1/home-1440x900.png)

<details>
<summary>More screenshots — Access and Action Center</summary>

**Manage Group Memberships**

![Mono365 group membership workbench](docs/operator-console-checkpoint-2/mgm-1440x900.png)

**Action Center — uncertain result**

![Mono365 Action Center showing an uncertain outcome](docs/operator-console-checkpoint-2/action-center-uncertain-1440x900.png)

</details>

*Captured from the actual PyQt6 application. Workflow screenshots use synthetic demo identities and tenant details; Home shows a disconnected session. No production tenant data is included.*

## Quick start

**Requirements:** Python 3.11+, macOS or Windows.

**macOS**

```bash
git clone https://github.com/cloudbydefault/Mono365.git
cd Mono365
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements-dev.txt
./.venv/bin/python run.py
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/cloudbydefault/Mono365.git
cd Mono365
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe run.py
```

For live Microsoft Graph administration, configure an Entra app under **Settings → Advanced deployment setup**. Exchange operations additionally require PowerShell 7 (`pwsh`) and the appropriate Microsoft modules. Actions depend on granted permissions and live eligibility checks.

## Development and releases

```bash
python -m compileall -q mono365 tests scripts
python -m pytest -q
```

The latest **published** prerelease is `0.27.0-rc.3`. The newer `0.27.0-rc.4` candidate must be built, verified and approved before publication. No production v0.27 release or first-party Windows installer is available yet.

- [Microsoft Entra app setup](docs/entra-app-registration.md)
- [Architecture and safety boundaries](docs/architecture.md)
- [v0.27 release readiness and UAT checklist](docs/release/v0.27-RELEASE-READINESS.md)
- [RC4 changelog](docs/release/v0.27.0-rc.4-CHANGELOG.md)
- [RC4 release readiness](docs/release/v0.27.0-rc.4-RELEASE-READINESS.md)
- [RC3 changelog](docs/release/v0.27.0-rc.3-CHANGELOG.md)
- [RC3 release readiness](docs/release/v0.27.0-rc.3-RELEASE-READINESS.md)

Run tenant-changing actions only with appropriate authorization; validate against test identities before production use.
