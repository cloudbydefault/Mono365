# Resizable table columns

Operators can drag column dividers in table headers to change widths. Layouts are remembered per table between Mono365 sessions.

## How to use

1. Hover the vertical divider between two column headers until the resize cursor appears.
2. Drag left or right to set the width.
3. Double-click a divider to size that column to its contents (where supported).
4. When the total width exceeds the view, scroll horizontally.
5. Right-click the **column header row** (above the data cells) or Control-click on macOS, and choose **Reset column widths** to restore that table’s defaults. Qt reports context-menu positions in **viewport** coordinates; the menu is shown at the correct global position from there.

Each table stores its layout independently under `config/table_columns.ini` in your Mono365 data folder. Tables that reuse the same column count for different data (for example Action Center plan preview or results) keep separate keys per schema so layouts are not mixed.

## Scope

This change affects data tables across Tools, Identity, Devices, Exchange, Access, Action Center, and related dialogs. It does not change row data, sorting, selection, or Microsoft Graph behavior.

## TAP Management (PR #68)

**Tools → TAP Management** **Associated** and **Legacy** cleanup tables use settings keys `tap_management.associated` and `tap_management.legacy` with the same resize and reset behavior.

Screenshots (TAP Management with manually resized cleanup columns):

- [screenshot-tap-management-before.png](./screenshot-tap-management-before.png)
- [screenshot-tap-management-after-resized.png](./screenshot-tap-management-after-resized.png)

Teams TAP cleanup panel (Settings) uses the same helper — see [screenshot-tap-cleanup-before.png](./screenshot-tap-cleanup-before.png).

See [TABLE_INVENTORY.md](./TABLE_INVENTORY.md) for the full list of settings keys.
