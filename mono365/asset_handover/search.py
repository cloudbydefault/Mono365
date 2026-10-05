"""Read-only Graph helpers for Asset Handover (users and Intune devices)."""

from __future__ import annotations

from mono365.graph.devices import GraphDevices, IncompleteManagedQuery
from mono365.graph.errors import GraphNotConnectedError, GraphPermissionError, GraphRequestError
from mono365.graph.models import LiveManagedDevice, LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.users import GraphUsers


class GraphUnavailable(RuntimeError):
    """Live Graph / Intune resolution is not available."""


def search_employees(
    graph: GraphSessionService | None,
    query: str,
    *,
    limit: int = 25,
) -> tuple[LiveUser, ...]:
    users = _users(graph)
    try:
        return users.find_assisted_candidates(query, limit=limit)
    except (GraphNotConnectedError, GraphPermissionError, GraphRequestError) as error:
        raise GraphUnavailable(str(error)) from error


def load_employee_profile(
    graph: GraphSessionService | None,
    object_id: str,
) -> LiveUser:
    users = _users(graph)
    try:
        return users.get(object_id)
    except (GraphNotConnectedError, GraphPermissionError, GraphRequestError) as error:
        raise GraphUnavailable(str(error)) from error


def search_managed_devices(
    graph: GraphSessionService | None,
    query: str,
    *,
    limit: int = 25,
) -> tuple[LiveManagedDevice, ...]:
    devices = _devices(graph)
    try:
        return devices.search_managed(query, limit=limit)
    except IncompleteManagedQuery as error:
        raise GraphUnavailable(
            "Intune device search could not complete."
        ) from error
    except (GraphNotConnectedError, GraphPermissionError, GraphRequestError) as error:
        raise GraphUnavailable(str(error)) from error


def _users(graph: GraphSessionService | None) -> GraphUsers:
    if graph is None:
        raise GraphUnavailable("Microsoft Graph is not connected.")
    try:
        return graph.graph_users()
    except GraphNotConnectedError as error:
        raise GraphUnavailable(str(error)) from error


def _devices(graph: GraphSessionService | None) -> GraphDevices:
    if graph is None:
        raise GraphUnavailable("Microsoft Graph is not connected.")
    try:
        return graph.graph_devices()
    except GraphNotConnectedError as error:
        raise GraphUnavailable(str(error)) from error
