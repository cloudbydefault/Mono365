import logging

import pytest

from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient


class FakeAuth:
    def __init__(self, token: str = "SECRET_TOKEN") -> None:
        self.token = token
        self.calls: list[frozenset[GraphCapability]] = []

    def acquire_access_token(self, capabilities, *, force_refresh=False):
        self.calls.append(capabilities)
        return self.token


class FakeResponse:
    def __init__(self, status_code: int, *, json_data=None, headers=None, content=b""):
        self.status_code = status_code
        self._json = json_data
        self.headers = headers or {}
        self.content = content

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeHttp:
    def __init__(self, responses):
        self._responses = list(responses)
        self.post_calls = []
        self.patch_calls = []

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        return self._responses.pop(0)

    def patch(self, url, **kwargs):
        self.patch_calls.append((url, kwargs))
        return self._responses.pop(0)


def test_revoke_sessions_posts_encoded_object_id(caplog) -> None:
    auth = FakeAuth()
    http = FakeHttp([FakeResponse(200, json_data={"value": True}, headers={"request-id": "rid"})])
    client = GraphMutationClient(auth, http=http)
    with caplog.at_level(logging.INFO):
        result = client.post(
            "/users/bbbb-bbbb/ revokeSignInSessions".replace(" ", ""),
            capability=GraphCapability.USER_REVOKE_SESSIONS,
        )
    assert result.success
    assert "SECRET_TOKEN" not in caplog.text
    assert auth.calls == [frozenset({GraphCapability.USER_REVOKE_SESSIONS})]
    url, kwargs = http.post_calls[0]
    assert "/users/bbbb-bbbb/revokeSignInSessions" in url
    assert kwargs["headers"]["Authorization"].endswith("SECRET_TOKEN")


def test_disable_user_patch_body() -> None:
    auth = FakeAuth()
    http = FakeHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    client.patch(
        "/users/target-id",
        capability=GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
        json_body={"accountEnabled": False},
    )
    _, kwargs = http.patch_calls[0]
    assert kwargs["json"] == {"accountEnabled": False}


def test_permission_error_surfaces_safely() -> None:
    auth = FakeAuth()
    http = FakeHttp(
        [
            FakeResponse(
                403,
                json_data={"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}},
                headers={"request-id": "req-403"},
            )
        ]
    )
    client = GraphMutationClient(auth, http=http)
    with pytest.raises(GraphPermissionError) as error:
        client.post(
            "/users/x/revokeSignInSessions",
            capability=GraphCapability.USER_REVOKE_SESSIONS,
        )
    assert error.value.details.request_id == "req-403"
    assert "SECRET_TOKEN" not in error.value.details.message


def test_network_error_maps_to_uncertain_outcome() -> None:
    from mono365.actions.operations import execute_revoke_sessions
    from mono365.actions.targets import ActionTarget, ActionTargetOrigin
    from mono365.actions.plan import TargetOutcome

    auth = FakeAuth()
    http = FakeHttp([])

    class BrokenHttp:
        def post(self, *_args, **_kwargs):
            raise ConnectionError("timeout")

        def patch(self, *_args, **_kwargs):
            raise ConnectionError("timeout")

    client = GraphMutationClient(auth, http=BrokenHttp())
    target = ActionTarget(
        target_type="user",
        object_id="user-id",
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )
    result = execute_revoke_sessions(target, client)
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_delete_reference_accepts_member_ref_path() -> None:
    auth = FakeAuth()

    class DelHttp:
        def delete(self, url, **kwargs):
            return FakeResponse(204, content=b"")

    client = GraphMutationClient(auth, http=DelHttp())
    gid = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"
    uid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    result = client.delete_reference(
        f"/groups/{gid}/members/{uid}/$ref",
        capability=GraphCapability.GROUP_MEMBERS_READWRITE,
    )
    assert result.success
    assert auth.calls == [frozenset({GraphCapability.GROUP_MEMBERS_READWRITE})]


def test_delete_reference_rejects_missing_ref_suffix() -> None:
    client = GraphMutationClient(FakeAuth())
    with pytest.raises(ValueError, match="reference"):
        client.delete_reference(
            "/groups/g1/members/u1",
            capability=GraphCapability.GROUP_MEMBERS_READWRITE,
        )


def test_delete_reference_rejects_wrong_capability() -> None:
    client = GraphMutationClient(FakeAuth())
    with pytest.raises(ValueError, match="GroupMember"):
        client.delete_reference(
            "/groups/g1/members/u1/$ref",
            capability=GraphCapability.USERS_READ,
        )


def test_delete_role_assignable_member_ref_requests_both_capabilities() -> None:
    auth = FakeAuth()

    class DelHttp:
        def delete(self, url, **kwargs):
            return FakeResponse(204, content=b"")

    client = GraphMutationClient(auth, http=DelHttp())
    gid = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"
    uid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    client.delete_role_assignable_group_member_reference(
        f"/groups/{gid}/members/{uid}/$ref",
    )
    assert auth.calls == [
        frozenset(
            {
                GraphCapability.GROUP_MEMBERS_READWRITE,
                GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
            }
        )
    ]


def test_delete_role_assignable_rejects_user_path() -> None:
    client = GraphMutationClient(FakeAuth())
    with pytest.raises(ValueError):
        client.delete_role_assignable_group_member_reference(
            "/users/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        )


def test_add_group_member_reference_posts_ref_body() -> None:
    auth = FakeAuth()
    http = FakeHttp([FakeResponse(204, content=b"")])
    client = GraphMutationClient(auth, http=http)
    gid = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"
    uid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    result = client.add_group_member_reference(gid, uid)
    assert result.success
    assert auth.calls == [frozenset({GraphCapability.GROUP_MEMBERS_READWRITE})]
    url, kwargs = http.post_calls[0]
    assert f"/groups/{gid}/members/$ref" in url
    assert kwargs["json"]["@odata.id"].endswith(f"/directoryObjects/{uid}")


def test_add_group_member_reference_rejects_empty_ids() -> None:
    client = GraphMutationClient(FakeAuth())
    with pytest.raises(ValueError, match="required"):
        client.add_group_member_reference("", "user-id")
    with pytest.raises(ValueError, match="required"):
        client.add_group_member_reference("group-id", "")


def test_add_group_member_reference_rejects_path_injection() -> None:
    client = GraphMutationClient(FakeAuth())
    with pytest.raises(ValueError, match="permitted"):
        client.add_group_member_reference("g1/extra", "user-id")


def test_network_error_does_not_retry_mutation() -> None:
    auth = FakeAuth()

    class BrokenHttp:
        def post(self, *_args, **_kwargs):
            raise ConnectionError("timeout")

        def patch(self, *_args, **_kwargs):
            raise ConnectionError("timeout")

    client = GraphMutationClient(auth, http=BrokenHttp())
    with pytest.raises(Exception):
        client.post("/users/x/revokeSignInSessions", capability=GraphCapability.USER_REVOKE_SESSIONS)
    assert len(auth.calls) == 1
