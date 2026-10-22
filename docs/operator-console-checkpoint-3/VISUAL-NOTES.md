# Checkpoint 3 visual notes

Screenshots were captured from the running PyQt6 `QMainWindow` and studio
dialogs on macOS (`platform=cocoa`). They are not HTML mockups.

| File | Surface |
| --- | --- |
| `identity-1440x900.png` / `identity-1050x700.png` | Identity inventory |
| `exchange-1440x900.png` / `exchange-1050x700.png` | Exchange hub |
| `tools-1440x900.png` / `tools-1050x700.png` | Tools hub |
| `resolve-upns-1440x900.png` | Resolve UPNs |
| `resolve-devices-1440x900.png` | Resolve Devices |
| `compare-groups-1440x900.png` | Compare User Groups |
| `compare-roles-1440x900.png` | Compare Entra Roles |
| `device-inventory-1440x900.png` | Device inventory |
| `autopilot-assignment-1440x900.png` | Autopilot assignment |
| `autopilot-cleanup-1440x900.png` | Autopilot cleanup |
| `intune-cleanup-1440x900.png` | Intune cleanup |
| `shared-mailbox-stacked-1440x900.png` | In-stack Shared mailbox permissions |
| `activity-1440x900.png` | Activity empty state |
| `groups-1440x900.png` | Groups placeholder (command palette only) |
| `settings-1440x900.png` / `settings-1050x700.png` | Settings |
| `asset-handover-1440x900.png` | Asset Handover studio |
| `exchange-studio-1440x900.png` | Exchange Permission Studio |
| `dl-membership-1440x900.png` | Distribution List Membership |
| `command-palette.png` | Command palette |
| `target-chooser.png` | Action target chooser |
| `tap-options.png` | Temporary Access Pass options |
| `password-reset-options.png` | Password reset options |
| `confirm-revoke.png` | Confirm revoke sessions |

Disconnected Graph/Exchange copy is live, not mockup sample tenants.

## Navigation audit

Walked Home → Identity → Access → Devices → Exchange → Tools → Action Center →
Activity → Settings, plus nested Tools/Devices/Exchange pages and studio
windows.

- No clipped primary controls at 1440×900
- At 1050×700 Identity table columns overflow into a dark horizontal scrollbar
  (intentional density); details sit in a side panel
- Tools and Exchange hub cards reflow as a 2-column grid at both sizes
- Nested crumbs: `Tools / Resolve UPNs`, `Devices & Assets / Autopilot
  assignment`, `Exchange / Shared mailbox permissions`
- Breadcrumb updates from a hidden nested view no longer leak onto other
  sections
- Destructive confirmations remain on Offboard, Autopilot cleanup, Intune
  cleanup, and matching Execute buttons
- Groups is command-palette only and leaves no sidebar item selected
- Exchange hub **Open →** still launches the dedicated Permission Studio
  window; the stacked Shared mailbox page remains available internally

## Matches to the Operator Console system

- Exchange and Tools hubs use the same `ActionCard` + `PageHeader` grid as Access
  and Devices
- Nested pages use `PageHeader`, `SecondaryAction` back controls, and shared
  `WorkflowStepper`
- Identity keeps a dense inventory table; operations stay compact buttons
- Cleanup, assignment, compare, and studio flows keep table density
- Settings, Activity, TAP, password reset, and offboarding pick up shared
  `QDialog` / `QGroupBox` / `QScrollBar` tokens
- Confirm Execute is `PrimaryAction` for revoke and `DestructiveAction` for
  offboard / Intune delete / Autopilot deregister

## Qt-specific differences and remaining limits

- Fusion still cannot do CSS blur, shadows, or masonry
- Technical tables stay native `QTableWidget` rows (intentional density)
- Exchange Permission Studio, DL Membership, and Asset Handover remain dedicated
  windows, not in-stack hub pages
- Groups administration is still unimplemented
- Command palette lists `Go to Groups` first because that command is registered
  before the sidebar workflows
- Resolve UPNs shows two primary-styled controls (`Resolve users` and
  `Apply selected suggestions`)
- Header status chips still elide at 1050×700 (`Tenant: Not connectec`,
  `Graph: Disconnecte`)
