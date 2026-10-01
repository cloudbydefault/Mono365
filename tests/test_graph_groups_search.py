"""Graph group search helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

from mono365.actions.offboarding_groups import classify_group
from mono365.graph.groups import (
    list_all_groups,
    search_groups_by_display_name_prefix,
    search_groups_by_mail,
)

_ROW = {
    "id": "g1",
    "displayName": "O'Brien Team",
    "groupTypes": [],
    "securityEnabled": True,
    "mailEnabled": False,
    "onPremisesSyncEnabled": False,
}


def test_search_groups_by_display_name_prefix_escapes_odata(monkeypatch) -> None:
    captured: list[str] = []

    def fake_fetch(client, path, **kwargs):
        captured.append(path)
        return (_ROW,), True

    monkeypatch.setattr(
        "mono365.graph.groups.fetch_collection_pages",
        fake_fetch,
    )
    client = MagicMock()
    groups, complete = search_groups_by_display_name_prefix(client, "O'Brien")
    assert complete is True
    assert len(groups) == 1
    assert groups[0].display_name == "O'Brien Team"
    assert "O%27%27Brien" in captured[0] or "O''Brien" in captured[0]


def test_search_groups_by_mail_requires_at() -> None:
    client = MagicMock()
    groups, complete = search_groups_by_mail(client, "not-an-email")
    assert groups == ()
    assert complete is True


def test_list_all_groups_classifies_rows(monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.graph.groups.fetch_collection_pages",
        lambda client, path, **kwargs: ((_ROW,), True),
    )
    client = MagicMock()
    groups, complete = list_all_groups(client)
    assert complete is True
    assert groups[0] == classify_group(_ROW)
