# Checkpoint 1 visual notes

Screenshots were captured from the running PyQt6 `QMainWindow` on macOS
(`platform=cocoa`, Retina 2×). They are not HTML mockups.

| File | Window size | Page |
| --- | --- | --- |
| `home-1440x900.png` | 1440×900 | Home |
| `devices-1440x900.png` | 1440×900 | Devices & Assets |
| `home-1050x700.png` | 1050×700 | Home |
| `devices-1050x700.png` | 1050×700 | Devices & Assets |

Pixel dimensions in the PNG files are 2× the logical window size because of
device-pixel-ratio 2.

## Matches to the approved mockups

- Official monkey mark, Mono365 title, and Operator Console subtitle
- Icon navigation with WORKFLOWS / OPERATIONS sections
- Blue selected row (fill + left accent), not a generic invert
- Compact header with tenant, Graph, and reports chips plus Search / Targets / ⌘K
- Home action-card grid with category accents, icon wells, and Open →
- Devices two-column grid with inventory, Autopilot assignment, Autopilot
  cleanup, Intune cleanup, and Asset Handover
- Destructive Intune cleanup uses a rose accent, not a full red panel
- Compact 1050×700 Home reflows to two columns

## Qt-specific differences

- Fusion/QSS cannot reproduce CSS blur, drop shadows, or backdrop filters.
  Card elevation is a tinted fill plus a 3px category accent bar.
- Qt does not resolve the `SF Pro Text` family name. The shell uses the native
  macOS system UI font instead of forcing a missing web stack.
- Status chips show **live** values (`Tenant: Not connected`,
  `Graph: Disconnected`, `Reports: No data`) rather than mock copy.
- Header chips elide with a tooltip when the 1050×700 header is tight; the
  disconnected labels in these captures still fit.
- Phosphor Regular strokes are slightly lighter than some mockup glyphs.
- The selected nav row is a QSS checked state, not a CSS gradient/glow.
- Page titles live in the content `PageHeader`. The top bar crumb is kept for
  tests but hidden, matching the mockups’ compact header.
- Unmigrated workflows (Manage Group Memberships, Action Center, Identity,
  Access, Exchange, Tools) still use their previous internal layouts.
