# Resizable table columns

Operators can drag column dividers in table headers to change widths. Layouts are remembered per table between Mono365 sessions.

## How to use

1. Hover the vertical divider between two column headers until the resize cursor appears.
2. Drag left or right to set the width.
3. Double-click a divider to size that column to its contents (where supported).
4. When the total width exceeds the view, scroll horizontally.
5. Right-click a table header and choose **Reset column widths** to restore that table’s defaults.

Each table stores its layout independently under `config/table_columns.ini` in your Mono365 data folder. Tables that reuse the same column count for different data (for example Action Center plan preview or results) keep separate keys per schema so layouts are not mixed.

## Scope

This change affects data tables across Tools, Identity, Devices, Exchange, Access, Action Center, and related dialogs. It does not change row data, sorting, selection, or Microsoft Graph behavior.

## TAP Management (PR #68)

When **Tools → TAP Management** is available (PR #68), its **Associated** and **Legacy** cleanup tables use settings keys `tap_management.associated` and `tap_management.legacy` with the same resize and reset behavior.

Screenshots (Teams TAP cleanup panel — same header interaction as TAP Management tables):

- [screenshot-tap-cleanup-before.png](./screenshot-tap-cleanup-before.png)
- [screenshot-tap-cleanup-after-resized.png](./screenshot-tap-cleanup-after-resized.png)

See [TABLE_INVENTORY.md](./TABLE_INVENTORY.md) for the full list of settings keys.
