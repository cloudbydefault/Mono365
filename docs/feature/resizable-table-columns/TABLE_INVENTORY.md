# Table column layout inventory (PR #69)

All keys are stored under `config/table_columns.ini` → `[tables/…]`.

| Settings key | Location |
| --- | --- |
| `views.activity.table` | Activity audit |
| `views.identities.inventory` | Identity inventory |
| `views.device_inventory.table` | Device inventory |
| `views.action_center.plan` | Action Center scope preview |
| `views.action_center.results.6` | Action Center results (6 columns) |
| `views.action_center.results.7` | Action Center results (7 columns) |
| `panels.teams_tap_cleanup.table` | Settings → Teams TAP cleanup |
| `dialogs.teams_tap_share.preview` | Share TAP via Teams preview |
| `dialogs.credential_result.table` | Credential created dialog |
| `views.compare_entra_roles.table` | Compare Entra roles |
| `views.compare_user_groups.table` | Compare user groups |
| `views.manage_group_memberships.table` | Manage group memberships |
| `views.manage_access_packages.assign` | Manage access packages (assign) |
| `views.manage_access_packages.current` | Manage access packages (current) |
| `views.resolve_upns.table` | Tools → Resolve UPNs |
| `views.resolve_devices.table` | Tools → Resolve devices |
| `views.intune_cleanup.table` | Intune cleanup |
| `views.autopilot_cleanup.table` | Autopilot cleanup |
| `views.autopilot_assignment.devices` | Autopilot assignment (devices) |
| `views.autopilot_assignment.users` | Autopilot assignment (users) |
| `widgets.bulk_user_selector.table` | Bulk user selector |
| `widgets.exchange_delegate_selector.results` | Exchange delegate search |
| `studios.distribution_list_membership.groups` | DL membership studio |
| `studios.asset_handover.devices` | Asset handover device search |
| `studios.asset_handover.outstanding` | Asset handover outstanding |
| `studios.asset_handover.history` | Asset handover history |
| `studios.exchange_permission.mailbox` | Exchange permission studio (mailboxes) |
| `studios.exchange_permission.group` | Exchange permission studio (groups) |
| `views.shared_mailbox_permissions.mailbox` | Shared mailbox permissions |
| `dialogs.offboarding_options.groups` | Offboarding options (groups) |
| `dialogs.offboarding_options.licenses` | Offboarding options (licenses) |
| `dialogs.offboarding_options.enterprise_apps` | Offboarding options (apps) |
| `dialogs.offboarding_options.access_packages` | Offboarding options (access packages) |
| `dialogs.offboarding_options.directory_roles` | Offboarding options (directory roles) |
| `tap_management.associated` | TAP Management associated cleanup (PR #68) |
| `tap_management.legacy` | TAP Management legacy cleanup (PR #68) |

## Prior resize modes (replaced)

These tables previously used `Stretch`, `ResizeToContents`, or `setStretchLastSection(True)`. PR #69 uses **Interactive** data columns, **Fixed** checkbox columns where needed, persisted layouts, and header **Reset column widths**.
