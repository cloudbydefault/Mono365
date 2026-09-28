"""Tests for ID-only direct group membership reads."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from mono365.graph.group_membership_read import (
    DirectGroupMembershipIdsResult,
    read_direct_group_membership_ids,
)


def test_read_membership_ids_collects_ids() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.group_membership_read.fetch_collection_pages",
        return_value=(
            ({"id": "11111111-1111-4111-8111-111111111101"}, {"not": "id"}),
            True,
        ),
    ):
        result = read_direct_group_membership_ids(client, "user-id")
    assert result.complete is True
    assert result.group_ids == frozenset(
        {"11111111-1111-4111-8111-111111111101"},
    )


def test_read_membership_ids_failure_not_complete() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.group_membership_read.fetch_collection_pages",
        side_effect=RuntimeError("network"),
    ):
        result = read_direct_group_membership_ids(client, "user-id")
    assert result.complete is False
    assert result.group_ids == frozenset()
