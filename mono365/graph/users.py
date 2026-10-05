"""Read-only Graph user endpoint adapter."""

from __future__ import annotations

from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.models import LiveUser


_SELECT = (
    "id,displayName,userPrincipalName,mail,accountEnabled,userType,"
    "externalUserState,onPremisesSyncEnabled,department,companyName,jobTitle"
)


class GraphUsers:
    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def get(self, identifier: str) -> LiveUser:
        payload = self._client.get(
            f"/users/{quote(identifier, safe='')}",
            capability=GraphCapability.USERS_READ,
            params={"$select": _SELECT},
        )
        return _live_user(payload)

    def find_by_upn(self, upn: str) -> tuple[LiveUser, ...]:
        escaped = upn.replace("'", "''")
        payload = self._client.get(
            "/users",
            capability=GraphCapability.USERS_READ,
            params={
                "$filter": f"userPrincipalName eq '{escaped}'",
                "$select": _SELECT,
                "$top": "2",
            },
        )
        values = payload.get("value")
        if not isinstance(values, list):
            return ()
        return tuple(_live_user(item) for item in values if isinstance(item, dict))

    def find_by_mail(self, mail: str) -> tuple[LiveUser, ...]:
        escaped = mail.replace("'", "''")
        payload = self._client.get(
            "/users",
            capability=GraphCapability.USERS_READ,
            params={
                "$filter": f"mail eq '{escaped}'",
                "$select": _SELECT,
                "$top": "2",
            },
        )
        values = payload.get("value")
        if not isinstance(values, list):
            return ()
        return tuple(_live_user(item) for item in values if isinstance(item, dict))

    def find_by_display_name(
        self,
        name: str,
        *,
        limit: int = 10,
    ) -> tuple[LiveUser, ...]:
        escaped = name.replace("'", "''")
        payload = self._client.get(
            "/users",
            capability=GraphCapability.USERS_READ,
            params={
                "$filter": f"displayName eq '{escaped}'",
                "$select": _SELECT,
                "$top": str(limit),
            },
        )
        values = payload.get("value")
        if not isinstance(values, list):
            return ()
        return tuple(_live_user(item) for item in values if isinstance(item, dict))

    def find_assisted_candidates(
        self,
        query: str,
        *,
        limit: int = 25,
    ) -> tuple[LiveUser, ...]:
        from mono365.actions.assisted_resolution import derive_search_anchors

        anchors = derive_search_anchors(query)
        if not anchors:
            return ()
        seen: dict[str, LiveUser] = {}
        cap = max(1, min(limit, 25))
        for anchor in anchors:
            for user in self._find_starts_with(anchor, limit=cap):
                seen[user.id.casefold()] = user
            if len(seen) >= cap:
                break
        return tuple(list(seen.values())[:cap])

    def _find_starts_with(self, anchor: str, *, limit: int) -> tuple[LiveUser, ...]:
        escaped = anchor.replace("'", "''")
        payload = self._client.get(
            "/users",
            capability=GraphCapability.USERS_READ,
            params={
                "$filter": (
                    f"startsWith(displayName,'{escaped}') or "
                    f"startsWith(userPrincipalName,'{escaped}')"
                ),
                "$select": _SELECT,
                "$top": str(limit),
            },
        )
        values = payload.get("value")
        if not isinstance(values, list):
            return ()
        return tuple(_live_user(item) for item in values if isinstance(item, dict))


def _live_user(payload: dict[str, object]) -> LiveUser:
    object_id = payload.get("id")
    if not isinstance(object_id, str) or not object_id:
        raise ValueError("Graph user response is missing id")
    return LiveUser(
        id=object_id,
        display_name=_text(payload.get("displayName")),
        user_principal_name=_text(payload.get("userPrincipalName")),
        mail=_text(payload.get("mail")),
        account_enabled=(
            payload.get("accountEnabled")
            if isinstance(payload.get("accountEnabled"), bool)
            else None
        ),
        user_type=_text(payload.get("userType")),
        external_user_state=_text(payload.get("externalUserState")),
        on_premises_sync_enabled=(
            payload.get("onPremisesSyncEnabled")
            if isinstance(payload.get("onPremisesSyncEnabled"), bool)
            else None
        ),
        department=_text(payload.get("department")),
        company_name=_text(payload.get("companyName")),
        job_title=_text(payload.get("jobTitle")),
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
