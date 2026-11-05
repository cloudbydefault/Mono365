"""TAP Management dashboard — data sources and limitations."""

# TAP Management dashboard

## Purpose

**Tools → TAP Management** is an operational overview for **explicitly resolved users**. It consolidates visibility from merged TAP create/share (#65), revoke (#66), and Teams early cleanup (#67) workflows without replacing those flows.

## Data sources

| Area | Source | Notes |
| --- | --- | --- |
| User identity | Live Microsoft Graph via `GraphUsers` and assisted ranking | Same resolution rules as Revoke TAP; ambiguous matches require explicit selection |
| TAP metadata | Graph `temporaryAccessPassMethods` (read-only) | Uses existing `UserAuthMethod-TAP.ReadWrite.All`; **no TAP secrets** are shown or stored |
| Teams cleanup | Local HMAC-verified `TapMessageCleanupStore` | Read-only on the dashboard; filtered to **current tenant** and **signed-in operator** as original sender |

## TAP states

The dashboard distinguishes **No TAP**, **Unknown** (for example multiple methods), **Permission denied**, **Network error**, and loaded metadata. Errors are never silently shown as “No TAP”.

## Cleanup tables

- **Associated** — records with `tap_slots`, optionally filtered to the resolved user’s object ID.
- **Legacy** — records without TAP slot metadata (early cleanup unavailable; scheduled expiration may still apply).

This is **not** a tenant-wide Teams message audit—only cleanup records this Mono365 installation tracks for the current operator.

## Actions

- **Refresh** — re-read Graph TAP metadata and reload local cleanup records (no Graph DELETE).
- **Open Revoke TAP** — existing revoke workflow with verified UPN prefilled.
- **Create TAP** — existing identity create-TAP action.
- **Inspect cleanup record** — read-only detail dialog; no delete from the table.

Revoke, early cleanup, and soft-delete still use their existing confirmation dialogs, session binding, and claim semantics.

## Command palette

`tools.tap_management` opens the dashboard. **Revoke Temporary Access Pass** remains available separately on the Tools hub.
