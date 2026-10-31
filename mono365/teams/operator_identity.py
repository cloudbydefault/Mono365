"""Resolve signed-in operator identity from GET /me for Teams Checkpoint A."""

from __future__ import annotations

from collections.abc import Mapping

from mono365.graph.models import GraphSession


class TeamsOperatorIdentityError(ValueError):
    """Graph /me did not return a usable operator object ID."""


def operator_object_id_from_me_profile(
    profile: Mapping[str, object],
    session: GraphSession,
) -> str:
    """Require a non-empty operator id from Graph /me; never substitute the session cache."""

    operator = session.operator
    if operator is None:
        raise TeamsOperatorIdentityError("Signed-in operator identity is unavailable.")
    raw_id = profile.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise TeamsOperatorIdentityError(
            "Microsoft Graph /me did not return an operator object identifier."
        )
    operator_id = raw_id.strip()
    if operator_id.casefold() != operator.object_id.strip().casefold():
        raise TeamsOperatorIdentityError(
            "Operator identity from Graph does not match the signed-in session."
        )
    return operator_id
