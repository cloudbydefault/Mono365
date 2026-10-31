"""PIM for Groups eligibility discovery for delete-user protection (Graph v1.0)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphPermissionError,
    GraphRequestError,
)

logger = logging.getLogger(__name__)

_PIM_GROUP_DISCOVERY_PERMISSION = (
    "Microsoft Graph denied PIM for Groups eligibility discovery. Grant "
    "PrivilegedEligibilitySchedule.Read.AzureADGroup and ensure the operator "
    "has permission to read privileged access schedules."
)
_PIM_GROUP_DISCOVERY_NETWORK = (
    "Microsoft Graph could not be reached while discovering PIM for Groups "
    "eligibility schedules."
)
_PIM_GROUP_DISCOVERY_NO_TOKEN = (
    "PIM for Groups eligibility permission is not available in the current "
    "Mono365 session. Sign out and reconnect after admin consent."
)
_PIM_GROUP_DISCOVERY_UNEXPECTED = (
    "PIM for Groups eligibility discovery failed due to an unexpected error."
)


@dataclass(frozen=True, slots=True)
class PimGroupEligibilityScheduleInventory:
    schedule_instance_id: str
    group_id: str


def discover_pim_group_eligibility_schedule_instances(
    client: GraphClient,
    object_id: str,
    *,
    strict_collection: bool = False,
) -> tuple[tuple[PimGroupEligibilityScheduleInventory, ...], bool, str | None]:
    """List PIM for Groups eligibility schedule instances for a user principal."""

    filter_value = f"principalId eq '{object_id}'"
    path = (
        "/identityGovernance/privilegedAccess/group/eligibilityScheduleInstances"
        f"?$filter={quote(filter_value, safe='')}"
    )
    try:
        rows, pages_complete = fetch_collection_pages(
            client,
            path,
            capability=GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ,
            strict_collection=strict_collection,
        )
    except GraphNotConnectedError:
        return (), False, _PIM_GROUP_DISCOVERY_NO_TOKEN
    except GraphPermissionError as error:
        return (), False, _format_error(_PIM_GROUP_DISCOVERY_PERMISSION, error.details.request_id)
    except GraphNetworkError:
        return (), False, _PIM_GROUP_DISCOVERY_NETWORK
    except GraphRequestError as error:
        return (), False, _format_error(error.details.message, error.details.request_id)
    except Exception:
        logger.exception("Unexpected PIM for Groups eligibility discovery failure")
        return (), False, _PIM_GROUP_DISCOVERY_UNEXPECTED

    items: list[PimGroupEligibilityScheduleInventory] = []
    row_complete = True
    for row in rows:
        schedule_id = row.get("id")
        group_id = row.get("groupId")
        if not isinstance(schedule_id, str) or not schedule_id:
            row_complete = False
            continue
        if not isinstance(group_id, str) or not group_id:
            row_complete = False
            continue
        items.append(
            PimGroupEligibilityScheduleInventory(
                schedule_instance_id=schedule_id,
                group_id=group_id,
            )
        )
    return tuple(items), pages_complete and row_complete, None


def _format_error(message: str, request_id: str | None) -> str:
    if request_id:
        return f"{message} (Request ID: {request_id})"
    return message
