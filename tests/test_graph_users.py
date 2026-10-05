from mono365.graph.client import GraphClient
from mono365.graph.users import GraphUsers


class FakeAuth:
    def acquire_access_token(self, capabilities, *, force_refresh=False):
        return "token"


class RecordingHttp:
    def __init__(self) -> None:
        self.get_calls: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        return _FakeResponse(
            {
                "value": [
                    {
                        "id": "11111111-1111-4111-8111-111111111111",
                        "displayName": "Jonathan DUTHIL",
                        "userPrincipalName": "jonathan@example.test",
                        "mail": "jonathan@example.test",
                        "accountEnabled": True,
                        "userType": "Member",
                    }
                ]
            }
        )


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self._payload = payload
        self.headers = {}

    def json(self):
        return self._payload


def test_find_by_display_name_uses_exact_filter_and_select() -> None:
    http = RecordingHttp()
    users = GraphUsers(GraphClient(FakeAuth(), http=http))
    matches = users.find_by_display_name("Jonathan DUTHIL")
    assert len(matches) == 1
    assert matches[0].display_name == "Jonathan DUTHIL"
    _, kwargs = http.get_calls[0]
    params = kwargs["params"]
    assert params["$filter"] == "displayName eq 'Jonathan DUTHIL'"
    assert "displayName" in params["$select"]
    assert "department" in params["$select"]
    assert "companyName" in params["$select"]
    assert "jobTitle" in params["$select"]
    assert params["$top"] == "10"
    assert kwargs["headers"]["Authorization"].startswith("Bearer ")


def test_find_by_display_name_escapes_apostrophes() -> None:
    http = RecordingHttp()
    users = GraphUsers(GraphClient(FakeAuth(), http=http))
    users.find_by_display_name("O'Brien")
    _, kwargs = http.get_calls[0]
    assert kwargs["params"]["$filter"] == "displayName eq 'O''Brien'"


def test_find_by_display_name_respects_limit() -> None:
    http = RecordingHttp()
    users = GraphUsers(GraphClient(FakeAuth(), http=http))
    users.find_by_display_name("Team", limit=3)
    _, kwargs = http.get_calls[0]
    assert kwargs["params"]["$top"] == "3"


def test_find_by_display_name_requests_users_collection() -> None:
    http = RecordingHttp()
    GraphUsers(GraphClient(FakeAuth(), http=http)).find_by_display_name("User")
    url, _ = http.get_calls[0]
    assert url.endswith("/users")
