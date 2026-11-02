"""Map production actions to navigation targets for fresh-operation UX."""

from __future__ import annotations

from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_DELETE_USERS,
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_DISABLE_USERS,
    ACTION_MANAGE_ACCESS_PACKAGES,
    ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
    STUDIO_DL_MEMBERSHIP_ACTION_IDS,
    STUDIO_EXCHANGE_ACTION_IDS,
)

IDENTITY_PRODUCTION_ACTION_IDS = frozenset(
    {
        ACTION_REVOKE_SESSIONS,
        ACTION_DISABLE_USERS,
        ACTION_RESET_PASSWORD,
        ACTION_CREATE_TAP,
        ACTION_DELETE_USERS,
        ACTION_OFFBOARD_USERS,
    }
)


def workflow_origin_section(action_id: str) -> str | None:
    """Primary shell section for returning to a workflow after **New action**."""

    if action_id in IDENTITY_PRODUCTION_ACTION_IDS:
        return "home"
    if action_id in {
        ACTION_MANAGE_GROUP_MEMBERSHIPS,
        ACTION_MANAGE_ACCESS_PACKAGES,
    }:
        return "access"
    if action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
        return "tools"
    if action_id in {
        ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        ACTION_DELETE_INTUNE_DEVICES,
    }:
        return "devices"
    if action_id in STUDIO_EXCHANGE_ACTION_IDS or action_id in STUDIO_DL_MEMBERSHIP_ACTION_IDS:
        return "exchange"
    return None
