# Checkpoint 2 visual notes

Screenshots were captured from the running PyQt6 `QMainWindow` on macOS
(`platform=cocoa`). They are not HTML mockups.

| File | Window | Surface |
| --- | --- | --- |
| `mgm-1440x900.png` | 1440×900 | Manage Group Memberships (Memberships step) |
| `mgm-1050x700.png` | 1050×700 | Same workbench, compact header breadcrumb |
| `access-packages-1440x900.png` | 1440×900 | Manage Access Packages (Packages step) |
| `action-center-empty-1440x900.png` | 1440×900 | Action Center empty state |
| `action-center-succeeded-1440x900.png` | 1440×900 | Terminal succeeded result |
| `action-center-uncertain-1440x900.png` | 1440×900 | Terminal uncertain result |

Users, group rows, and access-package rows in the workbench captures were
injected through the existing resolver and `populate_rows` paths so the
screenshots show live widgets rather than mockup copy. The header Graph chip
remains disconnected because capture does not attach a tenant session.

## Matches to the approved mockups

- Sidebar monkey logo is the official artwork at 40×40 logical pixels, scaled
  with the screen device-pixel ratio
- Context breadcrumb `Access / Manage Group Memberships` (and Packages)
- Users → Memberships/Packages → Review stepper
- Selected-user chips instead of a long concatenated line
- Teal Add/Assign and mauve Remove work panels
- Prominent blue **Review Changes** control
- Action Center result banner distinguishes Succeeded, Partial, Uncertain, and
  Failed in words, not color alone
- **New action** is primary after a terminal result; Uncertain is not treated
  as success

## Qt-specific differences

- Fusion cannot do CSS blur, shadows, or masonry. Panels use tinted fills and a
  3px accent bar.
- Group search tables are native `QTableWidget` rows, not custom HTML cards.
  At 1050×700 the Manage status column elides; a tooltip still has the full
  classification.
- Empty Add/Remove tables appear until Graph search runs; that is live
  behavior, not placeholder sample groups from the mockup.
- At 1050×700 the breadcrumb elides to `Access / Manage Group M…` and the
  tenant/Graph/report chips shrink. The full crumb remains on the tooltip.
- Unmigrated studios (Exchange, Autopilot, Intune cleanup internals) still use
  their previous internal layouts.
